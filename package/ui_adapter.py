"""Adapt the active Network UI by structure, never by a version/hash allowlist.

Vendor source stays on the appliance. An installation records its exact originals
and generated hashes for later maintenance/removal; hashes are not compatibility
requirements. Unsupported structural changes fail before any system file write.
"""
import hashlib
import json
from pathlib import Path
import re
from compatibility import ENTRY
from portal_compatibility import stock_portal, patch_portal

BASE = '/usr/lib/unifi/webapps/ROOT/app-unifi'
PORTAL = '/usr/share/unifi-core/app/node_modules/@ubnt/unifi-portal/dist/local/index.html'
MARKER = '/* AWG-NATIVE-ADAPTER */'
IDENT = r'[A-Za-z_$][\w$]*'
WEBPACK_ID = r'[0-9]+(?:[eE]\+?[0-9]{1,2})?'
CHUNK_TABLE = rf'\.push\(\[\[({WEBPACK_ID}(?:,{WEBPACK_ID})*)\],\{{'


def webpack_id(literal):
    # Minified webpack IDs are integer literals, e.g. 62e3 for chunk 62000.
    mantissa, _, exponent = literal.lower().partition('e')
    number = int(mantissa) * 10 ** int(exponent or 0)
    if number > 2**53 - 1:
        raise ValueError('Некорректный числовой идентификатор Network.')
    return number


def sha(data):
    return hashlib.sha256(data).hexdigest()


def once(text, before, after):
    if text.count(before) != 1:
        raise ValueError('Изменилась структура интерфейса: ' + before[:80])
    return text.replace(before, after, 1)


def unique(pattern, text):
    matches = list(re.finditer(pattern, text))
    if len(matches) != 1:
        raise ValueError('Не найден однозначный компонент интерфейса: ' + pattern[:90])
    return matches[0]


def inject_modules(text, modules, first=790001):
    anchor = unique(CHUNK_TABLE, text).group()
    for number in range(first, first + len(modules)):
        if re.search(r'\b' + str(number) + r'\(', text):
            raise ValueError('Номер модуля панели уже занят.')
    code = ''.join(str(first + n) + '(e,t,i){' + body + '},'
                   for n, body in enumerate(modules))
    return MARKER + once(text, anchor, anchor + code)


def panel_modules(package):
    modules = [(package / name).read_text() for name in ('panel-module.js', 'settings-panel.js', 'statistics-panel.js')]
    modules[0] = once(modules[0], '/* AWG_POLICIES */', (package / 'policies.js').read_text())
    server = once((package / 'server-panel.js').read_text(), '/* AWG_SERVER_VIEW */', (package / 'server-view.js').read_text())
    return modules + [once(server, '@@SERVER_CSS@@', json.dumps((package / 'server.css').read_text())),
                      (package / 'vpn-frame.js').read_text()]


def patch10(originals, modules):
    s = originals['settings.js'].decode()
    anchor = '{id:l.iB.VPN_CLIENT,path:l.iB.VPN_CLIENT,component:u.A},'
    s = once(s, anchor, anchor + '{id:"amnezia",path:"amnezia",component:i(790001).A},{id:"amnezia-server",path:"amnezia-server",component:i(790004).A},')
    anchor = '(0,s.jsx)(g.A,{title:(0,s.jsx)(p.sA,{id:"COMMON_SITE_TO_SITE_VPN"})'
    card = '(0,s.jsx)(g.A,{title:"AmneziaWG Client",description:"Подключения AmneziaWG и резервирование.",to:o.replace(/client$/, "amnezia"),isSelected:"amnezia"===t,connector:"amnezia"===t?(0,s.jsx)(M.A,{}):null}),'
    server_card = card.replace('"amnezia"', '"amnezia-server"').replace('AmneziaWG Client', 'AmneziaWG Server').replace('Подключения AmneziaWG и резервирование.', 'Удалённые устройства и их VPN-профили.')
    s = once(s, anchor, card + server_card + anchor)
    anchor = 'renderCell:({protocol:e,enabled:t})=>(0,n.jsx)(o.A,{color:t?"inherit":"disabled",children:(0,n.jsx)(l.sA,{id:e||"COMMON_FALLBACK"})})'
    after = 'renderCell:({protocol:e,enabled:t,network:w})=>(0,n.jsx)(o.A,{color:t?"inherit":"disabled",children:/^amneziawg-[1-4]\\.conf$/.test(w?.wireguard_client_configuration_filename||"")?"AmneziaWG":(0,n.jsx)(l.sA,{id:e||"COMMON_FALLBACK"})})'
    if s.count(anchor) == 1:
        s = once(s, anchor, after)
    else:
        print('! В штатной таблице останется обозначение WireGuard.')
    return {'settings.js': inject_modules(s, modules[:4]).encode()}


# Contracts for the native components used by the panel. These IDs are generated
# from source paths, not release numbers. Validate the required exports as well as
# semantic markers, so an unknown/colliding module cannot silently be used.
BINDINGS11 = {
    602086: (602086, (), ('exports=',)),
    977872: (977872, ('wA', 'd4'), ()),
    997872: (276328, ('A',), ('stateIcon', 'variant')),
    206725: (648461, ('A',), ('arrowSize', 'onChange', 'placeholder')),
    502129: (947331, ('A',), ('.Link', 'themeName')),
    553732: (836274, ('Sk', 'VS', 'ux', 'wR'), ('ID_FIELD', 'MODEL')),
    197571: (34677, ('Zl',), ('vpn',)),
    623568: (737272, ('EO',), ('trafficroutes',)),
    936069: (417175, ('iE',), ('target_devices', 'network_id')),
    581814: (112248, ('rR', 'hS', 'dY'), ('VPN_CLIENT="vpn-client"', 'FILE="file"')),
    794721: (483195, ('EF',), ('WIREGUARD_CLIENT',)),
    43506: (70250, ('A',), ('URLSearchParams',)),
    418905: (418905, ('u',), ('useContext',)),
    11203: (892381, ('Ay',), ('desktop-color-ublue-06-dark',)),
    309130: (583428, ('kc',), ()),
    742220: (175446, ('Ch',), ('WIREGUARD_CLIENT',)),
    909452: (166724, ('A',), ('speedTestData', 'animationBuffer')),
    122109: (641860, ('A',), ('Icon:', 'desktop-color-aqua-06-')),
    964978: (486843, ('A',), ('Icon:', 'desktop-color-purple-06-')),
    419284: (670274, ('b_',), ('hsla',)),
}

# The split UI also has a newer bundle layout (observed in 11.1.47). The
# renderer/actions retain their contracts, but module IDs and chunk placement
# changed. Select by validated structure, not by a maximum Network version.
BINDINGS11_1 = {
    602086: (902503, (), ('exports=',)),
    977872: (828193, ('wA', 'd4'), ('react.element',)),
    997872: (664439, ('A',), ('stateIcon', 'variant')),
    206725: (60483, ('A',), ('arrowSize', 'onChange', 'placeholder')),
    502129: (561928, ('A',), ('.Link', 'themeName')),
    553732: (974983, ('Sk', 'VS', 'ux', 'wR'), ('idField:', 'remove_references=true')),
    197571: (47674, ('Zl',), ('vpn',)),
    623568: (9794, ('EO',), ('trafficroutes',)),
    936069: (949340, ('iE',), ('target_devices', 'network_id')),
    581814: (458001, ('rR', 'hS', 'dY'), ('VPN_CLIENT="vpn-client"', 'FILE="file"')),
    794721: (386856, ('EF',), ('WIREGUARD_CLIENT',)),
    43506: (834967, ('A', 'N'), ('URLSearchParams', 'useCallback', 'split("/")')),
    418905: (541992, ('u',), ('useContext',)),
    11203: (29191, ('Ay',), ('desktop-color-ublue-06-dark',)),
    309130: (526393, ('kc',), ('desktop-spacing-base-02',)),
    909452: (298291, ('A',), ('speedTestData', 'animationBuffer')),
    122109: (297933, ('A',), ('Icon:', 'desktop-color-aqua-06-')),
    964978: (556222, ('A',), ('Icon:', 'desktop-color-purple-06-')),
    419284: (378929, ('b_',), ('hsla',)),
}

# Network 11.1.58 and 11.1.61 moved these four components together. Keep
# the 11.1.47 map intact and validate every export against the active bundle.
MOVED_COMPONENTS = {997872: 896348, 206725: 215216, 11203: 252914, 909452: 793876}
BINDINGS11_1_LATE = {
    key: (MOVED_COMPONENTS.get(key, number), exports, markers)
    for key, (number, exports, markers) in BINDINGS11_1.items()
}

# Verify the comparison uses the *enabled client count*. The minifier
# renames that variable across builds, including adjacent patch releases.
ACTIVE_CLIENT_LIMIT = re.compile(
    rf'(?<![\w$])(?P<count>{IDENT})={IDENT}\.filter\(\(\{{enabled:(?P<flag>{IDENT})\}}\)=>'
    rf'(?P=flag)\)\?\.length,{IDENT}=\({IDENT}\|\|{IDENT}\)\&\&(?P=count)<(?P<limit>[1-9][0-9]{{0,2}})(?=,)'
)


def has_export(body, name):
    # The newer bundler emits both getter objects and [name, kind, value]
    # arrays. Match the requested name exactly in either representation.
    name = re.escape(name)
    return bool(re.search(r'\b' + name + r':\s*\(\)\s*=>|"' + name + r'",[01],', body))


def validate_contract(index, number, exports=(), markers=()):
    body = index.get(number, ('', '', ''))[0]
    if not body or any(not has_export(body, x) for x in exports) or any(x not in body for x in markers):
        raise ValueError('Изменился необходимый компонент Network: ' + str(number))
    return body


# These imports affect appearance only. Missing native widgets get a local
# equivalent instead of blocking the routes or guessing a controller action.
PRESENTATION = {
    997872: ("i(997872).A", """({variant,children,...props})=>h('button',{...props,style:{font:'inherit',cursor:'pointer',padding:'7px 12px',border:0,borderRadius:5,color:variant==='primary'?'white':'var(--awg-blue)',background:variant==='primary'?'var(--awg-blue)':'transparent'}},children)"""),
    206725: ("i(206725).A", """({label,variant,width,...props})=>h('label',{style:{display:'block'}},label,h('input',{...props,style:{display:'block',width,font:'inherit',background:'var(--awg-panel)',color:'inherit',padding:8,border:'1px solid var(--awg-border)',borderRadius:5}}))"""),
    11203: ("i(11203).Ay","({'desktop-color-aqua-06-light':'#0998bd','desktop-color-purple-06-light':'#8145bc','desktop-color-aqua-06-dark':'#53ccf5','desktop-color-purple-06-dark':'#c083ef'})"),
    309130: ("i(309130).kc","'8px'"),
    122109: ("i(122109).A.Icon","()=>'↓ '"),
    964978: ("i(964978).A.Icon","()=>'↑ '"),
    419284: ("i(419284).b_","((value,alpha)=>value)"),
    742220: ("i(742220).Ch","null"),
    909452: ("React.lazy(()=>i.e(90645).then(()=>({default:i(909452).A})))","SimpleChart"),
}


def visual_fallbacks(modules, missing):
    for key in sorted(missing):
        before, after = PRESENTATION[key]
        modules = [code.replace(before,after) for code in modules]
    if missing:
        print('! Для части элементов будут использованы встроенные компоненты панели.')
    return modules


def split_bindings(index):
    modern = 902503 in index and 368340 in index and 186815 in index
    if modern:
        validate_contract(index, 368340, (), ('createElement=', 'useState=', 'useContext='))
        validate_contract(index, 186815, ('A2', 'gI', 'RR'), ('networkconf', '"_id"'))
    bindings = BINDINGS11_1 if modern else BINDINGS11
    resolved = {}
    for key, (number, exports, markers) in bindings.items():
        if key not in PRESENTATION:
            validate_contract(index,number,exports,markers)
        else:
            def matches(n):
                body = index.get(n, ('','',''))[0]
                return body and all(m in body for m in markers) and all(has_export(body, e) for e in exports)
            # Known IDs can move independently. Infer an unknown ID only for a
            # strongly identified widget, never for a selector or data mutation.
            candidates = [number]
            if modern and key in MOVED_COMPONENTS:
                candidates.append(MOVED_COMPONENTS[key])
            hits = [n for n in candidates if matches(n)]
            if not hits and modern and key in MOVED_COMPONENTS:
                reserved = {v[0] for v in bindings.values()} | set(MOVED_COMPONENTS.values())
                # A dashboard that renders the graph also references its props.
                # Only a module implementing the canvas renderer qualifies.
                extra = ('createLinearGradient(', 'desktop-color-data-down') if key==909452 else ()
                hits = [n for n in index if n not in reserved and matches(n)
                        and all(m in index[n][0] for m in extra)]
            if len(hits)!=1:
                continue
            number = hits[0]
        resolved[key] = (number,exports,markers)
    return resolved


def is_split_11_1(bindings):
    return bindings[602086][0] == BINDINGS11_1[602086][0]


def native_limit(index):
    """Only provide a pre-check when both count and warning describe the same value."""
    found = []
    for body, _, _ in index.values():
        if 'SETTINGS_VPN_CLIENT_LIMIT_REACHED' not in body:
            continue
        limits = [m['limit'] for m in ACTIVE_CLIENT_LIMIT.finditer(body)]
        if len(limits) == 1 and 'values:{max:' + limits[0] + '}' in body:
            found.append(int(limits[0]))
    return found[0] if len(found) == 1 else None


class ActiveFiles(dict):
    entry = ''


def active_bundle_files(base, metadata):
    """Ignore chunks retained from an older Network installation.

    Named entries come from the active manifest; split chunks must have their
    content hash in the active webpack entry's filename map.
    """
    entry = metadata.get('uiIndex', '')
    if not re.fullmatch(ENTRY, entry):
        raise ValueError('Не поддерживается точка загрузки интерфейса Network.')
    text = (base / entry).read_text()
    hashes = set(re.findall(r'"([a-fA-F0-9]{16,64})"', text))
    named = set(metadata.get('prefetch', [])) | {entry}
    files = ActiveFiles()
    files.entry = Path(entry).name
    for path in (base / 'react/js').glob('*.js'):
        match = re.fullmatch(r'.+\.([A-Za-z0-9_-]+)\.js', path.name)
        if 'react/js/' + path.name in named or (match and match[1] in hashes):
            files[path.name] = text if 'react/js/' + path.name == entry else path.read_text()
    return files


def dependency_chunks(index, files, roots):
    """Collect the native chunks needed before evaluating our injected panel.

    Components that were bundled in swai now live in separate chunks. Follow
    literal require calls only; do not execute the downloaded vendor source.
    The swai entry itself is already loaded by UniFi and has no chunk wrapper.
    """
    pending, visited, chunks = list(roots), set(), set()
    while pending:
        number = pending.pop()
        if number in visited:
            continue
        visited.add(number)
        if number not in index:
            raise ValueError('Не найдена зависимость Network: ' + str(number))
        body, filename, loader = index[number]
        match = re.search(CHUNK_TABLE, files[filename])
        if match:
            chunks.update(webpack_id(x) for x in match[1].split(','))
        elif filename != getattr(files,'entry',None) and not filename.startswith('swai.'):
            raise ValueError('Не определён файл загрузки Network: ' + filename)
        if loader:
            calls = r'(?<![\w$.])' + re.escape(loader) + rf'\(({WEBPACK_ID})\)'
            pending.extend(webpack_id(x) for x in re.findall(calls, body))
    return sorted(chunks)


def module_index(files):
    # Webpack emits numeric object methods. We only inspect text, never execute
    # vendor code during installation. Export and semantic checks follow below.
    pattern = re.compile(r'(?<=[{,])(' + WEBPACK_ID + r')\((' + IDENT + '(?:,' + IDENT + r'){0,2})\)\{')
    result = {}
    for filename, text in files.items():
        matches = list(pattern.finditer(text))
        for pos, match in enumerate(matches):
            end = matches[pos + 1].start() if pos + 1 < len(matches) else len(text)
            args = match[2].split(',')
            result[webpack_id(match[1])] = (text[match.end():end], filename, args[-1] if len(args) == 3 else '')
    return result


def available_module_ids(index):
    if any(n in index for n in range(790001, 790006)):
        raise ValueError('Номер модуля панели уже занят.')


def adapt_modules11(modules, files, index, bindings):
    optional = set(PRESENTATION)
    if is_split_11_1(bindings):
        optional.discard(742220)  # Extracted from the enabled-client count below.
    panel, settings, stats, server, frame = visual_fallbacks(modules, optional - set(bindings))
    panel = once(panel, 'NativeLayout=i(794612).A', 'NativeLayout=({children})=>children')
    server = once(server, 'NativeLayout=i(794612).A', 'NativeLayout=({children})=>children')
    panel = once(panel, ', Routes=i(969288)', '')
    panel = once(panel, 'policyPath=usePath(`${Routes.p7}?${Routes.Rp}=${Routes.HJ}`)',
                 'policyPath=usePath()("[site]/settings/policy-table")')
    if is_split_11_1(bindings):
        limit = native_limit(index)
        if limit is None:
            print('! Лимит VPN проверит UniFi при сохранении профиля.')
        panel = once(panel, 'i(742220).Ch', json.dumps(limit))
        chart_chunks = dependency_chunks(index, files, [bindings[909452][0]]) if 909452 in bindings else []
    else:
        chart_chunks = [59956, 25557, 44139]
    if 909452 in bindings:
        stats = once(stats, 'i.e(90645)', 'Promise.all(' + json.dumps(chart_chunks) + '.map(x=>i.e(x)))')
    mapping = {old: new[0] for old, new in bindings.items()}
    return [re.sub(r'\bi\((\d+)\)', lambda m: 'i(' + str(mapping.get(int(m[1]), int(m[1]))) + ')', code)
            for code in (panel, settings, stats, server, frame)]


def validate_modules10(files):
    index = module_index(files)
    available_module_ids(index)
    contracts = {old: exports for old, (_, exports, _) in BINDINGS11.items()}
    contracts.update({794612: ('A',), 969288: ('p7', 'Rp', 'HJ')})
    missing = set()
    for number, exports in contracts.items():
        body = index.get(number, ('', '', ''))[0]
        if not body or any(not re.search(r'\b' + x + r':\s*\(\)\s*=>', body) for x in exports):
            if number in PRESENTATION:
                missing.add(number)
                continue
            raise ValueError('Изменился необходимый компонент Network: ' + str(number))
    return missing


def with_device_aliases(router, index, bindings, require):
    """Optional integration with Network's manual/offline client picker.

    Never patch the controller, main bundle or global selectors. A changed
    internal cache API disables labels rather than breaking unrelated pages.
    """
    pattern = (r'(\{id:"\[site\]/settings/(?:objects(?:/\[recordId\])?|policy-table)",'
               r'routerPath:"[^"]+",bracketPath:"[^"]+",page:)(' + IDENT + r')(,layouts:)')
    if 790006 in index or len(re.findall(pattern, router)) != 3:
        return router, []
    numbers = {715934:568529, 656007:687776, 340240:382383, 626044:757223} if not is_split_11_1(bindings) else {}
    try:
        for n, exports, markers in ((715934, ('L5','oO','UU','QG'), ('withinHours:', 'extend:!0','fetchTime:Date.now()')),
                                     (656007, ('GB','xD'), ('withinHours:', '.flat()')),
                                     (340240, ('lW',), ()), (626044, ('N7',), ('OFFLINE="offline"',))):
            number = numbers.get(n,n)
            validate_contract(index, number, exports, markers)
            if not index[number][1].startswith('swai.'):
                return router, []
        if not any('.L5)' in b and '.UU)' in b and '.N7.OFFLINE' in b and 'withinHours:' in b and
                   'local_dns_record_enabled' in b and all('('+str(numbers.get(i,i))+')' in b
                   for i in (715934,656007,340240,626044)) for b,_,_ in index.values()):
            return router, []
    except ValueError:
        return router, []
    numbers.update({n:bindings[n][0] for n in (602086,977872)})
    body = Path(__file__).with_name('unifi-devices.js').read_text()
    body = re.sub(r'\bi\((\d+)\)', lambda m: 'i(' + str(numbers.get(int(m[1]), int(m[1]))) + ')', body)
    router = re.sub(pattern, lambda m:m[1]+require+'(790006)('+m[2]+')'+m[3], router)
    return router, [body]


def patch11(originals, modules, files):
    index = module_index(files)
    available_module_ids(index)
    bindings = split_bindings(index)
    modules = adapt_modules11(modules, files, index, bindings)
    router = originals['settings.js'].decode()
    route = unique(r'\{id:"\[site\]/settings/vpn/client",routerPath:":site/settings/vpn/client",bracketPath:"\[site\]/settings/vpn/client",page:(' + IDENT + r'),layouts:\[[^\]]+\],ancestorConfigs:\[[^\]]+\]\}', router)
    lazy = unique(re.escape(route[1]) + r'=\(0,(' + IDENT + r')\.lazy\)\(\(\)=>((?:Promise\.all\(\[[^\]]+\]\)|' + IDENT + r'\.e\(\d+\))\.then\((?:' + IDENT + r'\.bind\(' + IDENT + r',\d+\)|\(\)=>' + IDENT + r'\(\d+\))\))\)', router)
    require = unique(r'(\w+)\.r\(\w+\),\w+\.d\(\w+,\{default:', router)[1]
    load = lazy[2]
    if is_split_11_1(bindings):
        chunks = dependency_chunks(index, files, [x[0] for x in bindings.values()])
        load = 'Promise.all([' + load + ',...' + json.dumps(chunks) + '.map(x=>' + require + '.e(x))])'
    newroute = route[0].replace('/vpn/client', '/vpn/amnezia').replace('page:' + route[1] + ',',
        'page:(0,' + lazy[1] + '.lazy)(()=>'+load+'.then(()=>({default:' + require + '(790001).A}))),')
    server_route = newroute.replace('/vpn/amnezia', '/vpn/amnezia-server').replace('(790001).A','(790004).A')
    router = once(router, route[0], ','.join((route[0], newroute, server_route)))
    layout = originals['vpn-layout.js'].decode()
    sections = '["server","client","siteToSite"]'
    owners = [loader for body, _, loader in module_index({'layout': layout}).values() if sections in body]
    if len(owners) != 1 or not owners[0] or 'AwgVpnFrame' in layout:
        raise ValueError('Не найден модуль выбора вкладок VPN.')
    selected = unique(r'to:(' + IDENT + r')\.siteToSite,children:\(0,' + IDENT + r'\.jsx\)\('
                      + IDENT + r',\{isSelected:"siteToSite"===(' + IDENT + r')', layout)
    container = unique(r';return\(0,(' + IDENT + r')\.jsxs\)\((' + IDENT + r'\.A),\{'
                       r'(?=(?:\.\.\.[^{}]{1,100},)?children:\[\(0,\1\.jsxs\)\('
                       + IDENT + r'\.A,\{children:\[\(0,\1\.jsx\)\(' + IDENT + r'\.A,\{title:\(0,\1\.jsx\)\('
                       + IDENT + r'\.sA,\{id:"COMMON_VPN_SERVER")', layout)
    layout = once(layout, container[0], ';return(0,' + container[1] + '.jsxs)(AwgVpnFrame,{layout:'
                  + container[2] + ',active:' + selected[1] + '[' + selected[2] + '],')
    card = unique(r'\(0,(' + IDENT + r')\.jsx\)\((' + IDENT + r')\.A,\{title:\(0,\1\.jsx\)\(' + IDENT + r'\.sA,\{id:"COMMON_SITE_TO_SITE_VPN"\}\)', layout)
    newcard = '(0,'+card[1]+'.jsx)('+card[2]+'.A,{title:"AmneziaWG Client",description:"Подключения AmneziaWG и резервирование.",to:"[site]/settings/vpn/amnezia"}),'
    server_card = newcard.replace('AmneziaWG Client', 'AmneziaWG Server').replace('Подключения AmneziaWG и резервирование.', 'Удалённые устройства и их VPN-профили.').replace('/vpn/amnezia"', '/vpn/amnezia-server"')
    layout = once(layout, card[0], newcard + server_card + card[0])
    # Keep the section selection and spacing aligned with the native sidebar.
    declaration = unique(r',(' + IDENT + r')=' + re.escape(sections), layout)
    layout = once(layout, declaration[0], ',AwgVpnFrame=' + owners[0] + '(790005).A,' + declaration[1]
                  + '=["server","client","siteToSite","amnezia","amnezia-server"]')
    layout = once(layout, 'siteToSite:"[site]/settings/vpn/site-to-site"', 'siteToSite:"[site]/settings/vpn/site-to-site",amnezia:"[site]/settings/vpn/amnezia","amnezia-server":"[site]/settings/vpn/amnezia-server"')
    client = originals.get('vpn-client.js', b'').decode()
    pattern = r'children:\(0,(' + IDENT + r')\.jsx\)\((' + IDENT + r')\.sA,\{id:(' + IDENT + r')\.original\.protocol\|\|"COMMON_FALLBACK"\}\)'
    if len(re.findall(pattern,client)) == 1:
        cell = unique(pattern,client)
        client = MARKER + once(client, cell[0], 'children:/^amneziawg-[1-4]\\.conf$/.test('+cell[3]+'.original.network?.wireguard_client_configuration_filename||"")?"AmneziaWG":'+cell[0][9:])
    else:
        print('! В штатной таблице останется обозначение WireGuard.')
    router, labels = with_device_aliases(router,index,bindings,require)
    if labels:
        router = inject_modules(router, labels, first=790006)[len(MARKER):]
    return {'settings.js': inject_modules(router, modules[:4]).encode(),
            'vpn-layout.js': inject_modules(layout, modules[4:], first=790005).encode(),
            **({'vpn-client.js': client.encode()} if client else {})}


def discover(package, root, filesystem=Path('/')):
    base = filesystem / BASE.lstrip('/')
    metadata = json.loads((base / 'manifest.json').read_text())
    prefetch = metadata.get('prefetch', [])
    def asset(name):
        matches = [p for p in prefetch if re.fullmatch(r'react/js/' + re.escape(name) + r'\.[A-Za-z0-9_-]+\.js', p)]
        if len(matches) != 1:
            raise ValueError('Не найден активный файл интерфейса ' + name)
        return BASE + '/' + matches[0]
    targets = {'settings.js': asset('settings')}
    modern = any(re.fullmatch(r'react/js/settings-vpn-layout\.[A-Za-z0-9_-]+\.js', p) for p in prefetch)
    if modern:
        targets['vpn-layout.js'] = asset('settings-vpn-layout')
        try:
            targets['vpn-client.js'] = asset('settings-vpn-client')
        except ValueError:
            pass  # The list cell is only a cosmetic protocol label.
    if (filesystem / PORTAL.lstrip('/')).is_file():
        targets['portal-index.html'] = PORTAL
    else:
        print('! Нет локального загрузчика портала. После установки обновите страницу без кеша.')
    previous = json.loads((root / 'manifest.json').read_text()) if (root / 'manifest.json').is_file() else []
    originals = {}
    for source, target in targets.items():
        current = (filesystem / target.lstrip('/')).read_bytes()
        old = next((item for item in previous if item['target'] == target), None)
        if old and sha(current) in old['allowed'] and sha(current) != old['original']:
            current = (root / 'backup' / old['source']).read_bytes()
            if sha(current) != old['original']:
                raise ValueError('Повреждена исходная резервная копия ' + source)
        if MARKER.encode() in current or (source.endswith('.js') and b'790001(e,t,i)' in current):
            raise ValueError('Нет исходной резервной копии для установленного патча ' + source)
        originals[source] = current
    portal = originals.get('portal-index.html')
    if portal is not None:
        # The portal cache loader is optional. Unknown HTML stays untouched.
        if (b'portal-root' in portal and b'UNIFI_OS_MANIFEST' in portal
                and portal.count(b'<head>') == 1):
            originals['portal-index.html'] = stock_portal(portal)
        elif b'awg-native-cache.js' in portal:
            raise ValueError('Не удалось проверить ранее изменённый загрузчик UniFi OS.')
        else:
            del originals['portal-index.html']
            print('! Портал останется без изменений. Обновите страницу без кеша.')
    modules = panel_modules(package)
    files = active_bundle_files(base, metadata)
    # When upgrading, inspect the verified stock copies, including for collisions
    # with our own module identifiers in previously patched chunks.
    for source, target in targets.items():
        if source.endswith('.js'):
            files[Path(target).name] = originals[source].decode()
    if modern:
        patched = patch11(originals, modules, files)
    else:
        patched = patch10(originals, visual_fallbacks(modules,validate_modules10(files)))
    if 'portal-index.html' in originals:
        patched['portal-index.html'] = patch_portal(originals['portal-index.html'])
    manifest = [{'target': targets[name], 'source': name, 'original': sha(data),
                 'allowed': [sha(data), sha(patched[name])]} for name, data in originals.items()]
    return manifest, originals, patched
