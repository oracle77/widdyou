#!/usr/bin/env python3
"""fetch-deps.py — Widdyou Android 수동 빌드용 Maven 의존성 해결기.

배경: 이 VM에서는 Java 프로세스의 TCP가 샌드박스 정책으로 차단돼
sdkmanager·Gradle이 네트워크를 쓸 수 없다. curl(Python)은 되므로,
이 스크립트가 Google Maven + Maven Central에서 POM을 읽어 의존성
그래프를 resolve하고 AAR/JAR을 내려받아 deps-maven/ 아래에 저장한다.
Gradle 캐시 형식이 아니라, 수동 aapt2/javac/d8 빌드가 직접 읽는
평탄한 레이아웃이다: deps-maven/<group>/<artifact>/<version>/<file>.

사용법: python3 scripts/fetch-deps.py
결과: deps-maven/ + deps-lock.txt (group:artifact:version:type)
"""
import os
import re
import sys
import xml.etree.ElementTree as ET
from urllib.request import urlopen, Request
from urllib.error import HTTPError

GOOGLE_MAVEN = "https://dl.google.com/dl/android/maven2/"
CENTRAL = "https://repo.maven.apache.org/maven2/"

ROOT_DEPS = [
    ("androidx.appcompat", "appcompat", "1.7.1"),
    ("androidx.coordinatorlayout", "coordinatorlayout", "1.3.0"),
    ("androidx.core", "core-splashscreen", "1.2.0"),
    ("androidx.core", "core", "1.17.0"),
    ("androidx.activity", "activity", "1.11.0"),
    ("androidx.fragment", "fragment", "1.8.9"),
    ("androidx.webkit", "webkit", "1.14.0"),
    ("org.apache.cordova", "framework", "14.0.1"),
]

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "deps-maven")
OUT = os.path.normpath(OUT)

# 이 VM의 curl 계열은 프록시 env를 그대로 쓴다. urllib도 env 프록시를 쓴다.
def http_get(url):
    req = Request(url, headers={"User-Agent": "widdyou-deps/1.0"})
    with urlopen(req, timeout=60) as r:
        return r.read()

def maven_path(group, artifact, version, ext):
    return f"{group.replace('.', '/')}/{artifact}/{version}/{artifact}-{version}.{ext}"

def try_fetch(rel):
    for base in (GOOGLE_MAVEN, CENTRAL):
        try:
            return http_get(base + rel), base
        except HTTPError as e:
            if e.code == 404:
                continue
            raise
        except Exception:
            continue
    return None, None

def localname(tag):
    return tag.split('}')[-1]

def parse_xml(data):
    # 일부 POM에 정의되지 않은 엔티티(&nbsp; 등)가 있어 파싱 전 무해화
    if isinstance(data, bytes):
        data = data.decode('utf-8', 'replace')
    data = re.sub(r'&(?!amp;|lt;|gt;|quot;|apos;|#)', '&amp;', data)
    return ET.fromstring(data)

def parse_pom(data):
    root = parse_xml(data)
    props = {}
    managed = {}  # (group, artifact) -> version
    parent = None
    for el in root:
        n = localname(el.tag)
        if n == 'properties':
            for p in el:
                props[localname(p.tag)] = (p.text or '').strip()
        elif n == 'dependencyManagement':
            for deps in el:
                if localname(deps.tag) == 'dependencies':
                    for d in deps:
                        g = a = v = None
                        for f in d:
                            fn = localname(f.tag)
                            if fn == 'groupId': g = (f.text or '').strip()
                            elif fn == 'artifactId': a = (f.text or '').strip()
                            elif fn == 'version': v = (f.text or '').strip()
                        if g and a and v:
                            managed[(g, a)] = v
        elif n == 'parent':
            p = {}
            for f in el:
                p[localname(f.tag)] = (f.text or '').strip()
            parent = p
    return props, managed, parent

VAR_RE = re.compile(r'\$\{([^}]+)\}')

def subst(s, props):
    if not s:
        return s
    for _ in range(10):
        m = VAR_RE.search(s)
        if not m:
            break
        key = m.group(1)
        if key == 'project.version':
            val = props.get('__project_version__', '')
        else:
            val = props.get(key, '')
        s = s[:m.start()] + val + s[m.end():]
    return s

resolved = {}   # (group, artifact) -> (version, type, base)
pom_cache = {}
visiting = set()

def fetch_pom(group, artifact, version):
    key = (group, artifact, version)
    if key in pom_cache:
        return pom_cache[key]
    rel = maven_path(group, artifact, version, 'pom')
    data, base = try_fetch(rel)
    if data is None:
        print(f"  !! POM not found: {group}:{artifact}:{version}")
        pom_cache[key] = None
        return None
    pom_cache[key] = (data, base)
    return data, base

def collect_deps(group, artifact, version, depth=0):
    key = (group, artifact)
    # Gradle식 nearest-wins: 더 가까운(얕은) 선언이 이미 있으면 유지,
    # 더 얕은 경로로 다시 만나면 그 버전으로 교체하고 서브트리 재해결.
    if key in resolved and resolved[key][3] <= depth:
        return
    if key in visiting or depth > 12:
        return
    visiting.add(key)
    got = fetch_pom(group, artifact, version)
    if got is None:
        visiting.discard(key)
        return
    data, base = got
    props, managed, parent = parse_pom(data)
    # 부모 POM 체인에서 properties/managed를 병합
    chain = []
    p = parent
    while p and len(chain) < 5:
        pg, pa, pv = p.get('groupId'), p.get('artifactId'), p.get('version')
        if not (pg and pa and pv):
            break
        chain.append((pg, pa, pv))
        pdata = fetch_pom(pg, pa, pv)
        if pdata is None:
            break
        pprops, pmanaged, pparent = parse_pom(pdata[0])
        props = {**pprops, **props}
        managed = {**pmanaged, **managed}
        p = pparent
    # project.version
    root = parse_xml(data)
    for el in root:
        if localname(el.tag) == 'version':
            props['__project_version__'] = (el.text or '').strip()
    # artifact 타입: pom의 <packaging> (기본 jar)
    packaging = 'jar'
    for el in root:
        if localname(el.tag) == 'packaging':
            packaging = (el.text or 'jar').strip()
    resolved[key] = (version, packaging, base, depth)
    # 의존성 수집 — 최상위 <dependencies>만 (dependencyManagement 안은 제외)
    for child in root:
        if localname(child.tag) != 'dependencies':
            continue
        for d in child:
            if localname(d.tag) != 'dependency':
                continue
            g = a = v = scope = None
            optional = False
            dtype = None
            for f in d:
                fn = localname(f.tag)
                if fn == 'groupId': g = (f.text or '').strip()
                elif fn == 'artifactId': a = (f.text or '').strip()
                elif fn == 'version': v = (f.text or '').strip()
                elif fn == 'scope': scope = (f.text or '').strip()
                elif fn == 'optional': optional = (f.text or '').strip() == 'true'
                elif fn == 'type': dtype = (f.text or '').strip()
            if not g or not a or optional:
                continue
            if scope in ('test', 'provided'):
                continue
            if v is None:
                v = managed.get((g, a))
            if v is None:
                print(f"  !! no version for {g}:{a} (from {group}:{artifact})")
                continue
            v = subst(v, props)
            if not v:
                print(f"  !! unresolvable version for {g}:{a}")
                continue
            # 버전 범위 [x] / (x,y) → 하한으로 고정 (수동 빌드는 범위 해석 안 함)
            m = re.match(r'^[\[\(]([^,\]\)]+)', v)
            if m:
                v = m.group(1)
            collect_deps(g, a, v, depth + 1)
    visiting.discard(key)

def main():
    os.makedirs(OUT, exist_ok=True)
    for g, a, v in ROOT_DEPS:
        print(f"[root] {g}:{a}:{v}")
        collect_deps(g, a, v)
    # 버전 정렬 (Gradle의 conflict resolution과 동일): kotlin-stdlib과
    # stdlib-jdk7/jdk8은 같은 버전을 써야 한다. 섞이면 d8이 중복 클래스로 실패한다.
    stdlib_ver = resolved.get(("org.jetbrains.kotlin", "kotlin-stdlib"), (None,))[0]
    if stdlib_ver:
        for sub in ("kotlin-stdlib-jdk7", "kotlin-stdlib-jdk8"):
            key = ("org.jetbrains.kotlin", sub)
            if key in resolved and resolved[key][0] != stdlib_ver:
                print(f"[align] {sub}: {resolved[key][0]} -> {stdlib_ver}")
                del resolved[key]
                collect_deps("org.jetbrains.kotlin", sub, stdlib_ver, depth=1)
    print(f"\n[resolved] {len(resolved)} artifacts")
    lock = []
    for (g, a), (v, pkg, base, _d) in sorted(resolved.items()):
        ext = 'aar' if pkg == 'aar' else 'jar'
        rel = maven_path(g, a, v, ext)
        dest = os.path.join(OUT, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if not os.path.exists(dest):
            data, _ = try_fetch(rel)
            if data is None:
                print(f"  !! artifact not found: {g}:{a}:{v} ({ext})")
                continue
            with open(dest, 'wb') as f:
                f.write(data)
            print(f"  + {g}:{a}:{v} ({ext}, {len(data)} B)")
        lock.append(f"{g}:{a}:{v}:{ext}")
    with open(os.path.join(os.path.dirname(OUT), 'deps-lock.txt'), 'w') as f:
        f.write('\n'.join(lock) + '\n')
    print(f"[lock] {len(lock)} entries -> deps-lock.txt")
    # 오래된 버전 디렉토리 정리 (lock에 없는 버전은 디스크에서 제거)
    keep = set()
    for entry in lock:
        g, a, v, _ext = entry.split(':')
        keep.add(os.path.join(OUT, g.replace('.', '/'), a, v))
    for root, dirs, _files in os.walk(OUT):
        for d in list(dirs):
            p = os.path.join(root, d)
            rel = os.path.relpath(p, OUT)
            if rel.count(os.sep) == 2 and p not in keep:
                print(f"  - stale: {rel}")
                import shutil as _sh
                _sh.rmtree(p)
                dirs.remove(d)

if __name__ == '__main__':
    main()
