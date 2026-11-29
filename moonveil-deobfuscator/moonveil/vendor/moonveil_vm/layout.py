from builtins import Exception as exception
import re
from . import detect, lemit

def extract_fld(ast):
    des = detect.find_deserializer(ast)
    tbl15 = None

    def find_tbls(node):
        nonlocal tbl15
        if not isinstance(node, (list, tuple)) or not node:
            return
        if node[0] == 'table' and len(node[1]) == 15:
            tbl15 = node
            return
        for c in node:
            find_tbls(c)
    for st in ast:
        if st[0] == 'local' and st[1] == [des]:
            find_tbls(st[2][0])
            break
    t15_keys = {lemit.e_fn(kv[1]): lemit.e_fn(kv[2]) for kv in tbl15[1]}
    var_expr = {}
    fld_assign = {}
    var_from_30 = None
    kind_key = None

    def visit(node):
        nonlocal var_from_30, kind_key
        if not isinstance(node, (list, tuple)) or not node:
            return
        if node[0] == 'assign':
            for target, val in zip(node[1], node[2]):
                vs = lemit.e_fn(val)
                if target[0] == 'name':
                    var_expr[target[1]] = vs
                    if ',30)' in vs or '[2]' in vs:
                        var_from_30 = target[1]
                    if '65535' in vs:
                        var_expr[target[1]] = 'D_VAL'
                    elif '32768' in vs or '65536' in vs:
                        var_expr[target[1]] = 'sD_VAL'
                    elif '8388608' in vs or '16777216' in vs:
                        var_expr[target[1]] = 'sE_VAL'
                elif target[0] == 'index' and target[2][0] == 'num':
                    fld_key = str(target[2][1])
                    if fld_key in t15_keys:
                        if var_from_30 and vs == var_from_30:
                            kind_key = fld_key
                        fld_assign.setdefault(fld_key, []).append((vs, var_expr.get(vs)))
        for c in node:
            visit(c)
    for st in ast:
        if st[0] == 'local' and st[1] == [des]:
            visit(st[2][0])
            break
    fld_value = {}
    if kind_key:
        fld_value['kind'] = kind_key
    for k, vlist in fld_assign.items():
        vstrs = [s for s, _ in vlist]
        for s, tag in vlist:
            if ',8),255)' in s or ',8), 255)' in s or ', 8), 255)' in s:
                fld_value['A'] = k
            elif ',16),255)' in s or ',16), 255)' in s:
                fld_value['B'] = k
            elif ',24),255)' in s or ',24), 255)' in s:
                fld_value['C'] = k
            elif '31,1)' in s or '31, 1)' in s:
                fld_value['f1'] = k
                m = re.search('\\[(\\d+)\\]', s)
                if m:
                    fld_value['aux'] = m.group(1)
            elif tag == 'D_VAL':
                fld_value['D'] = k
            elif tag == 'sD_VAL':
                fld_value['sD'] = k
            elif tag == 'sE_VAL':
                fld_value['sE'] = k
        if len(vstrs) >= 5:
            fld_value['k1'] = k
        elif len(vstrs) == 2 and any(('[' in s and '+ 1]' in s for s in vstrs)):
            fld_value['k2'] = k
        elif len(vstrs) == 1 and any(('[' in s and '+ 1]' in s for s in vstrs)) and (k not in fld_value.values()):
            fld_value['k3'] = k
    op_key = None
    try:
        from . import vmhandlers
        m = vmhandlers.machine_type(ast)
        fetch1 = m.fetch[1]
        for val in fetch1[2]:
            if val[0] == 'index' and val[1][0] == 'name' and (val[1][1] == m.qvar):
                if val[2][0] == 'num':
                    op_key = str(val[2][1])
    except exception:
        pass
    if op_key:
        fld_value['op'] = op_key
    for k, v in t15_keys.items():
        if v not in ('0', 'nil') and k not in fld_value.values():
            if k == kind_key:
                fld_value['kind'] = k
            elif 'op' not in fld_value:
                fld_value['op'] = k
    if 'kind' not in fld_value and kind_key:
        fld_value['kind'] = kind_key
    return fld_value

def extract_proto(ast, target, h_text):
    des = detect.find_deserializer(ast)
    tbl6 = None

    def find_tbls(node):
        nonlocal tbl6
        if not isinstance(node, (list, tuple)) or not node:
            return
        if node[0] == 'table' and len(node[1]) == 6:
            tbl6 = node
            return
        for c in node:
            find_tbls(c)
    for st in ast:
        if st[0] == 'local' and st[1] == [des]:
            find_tbls(st[2][0])
            break
    t6_keys = [lemit.e_fn(kv[1]) for kv in tbl6[1]]
    proto_value = {}
    int_keys = []
    for k in t6_keys:
        val = target.get(k)
        if isinstance(val, dict):
            first_v = next(iter(val.values())) if val else None
            if isinstance(first_v, dict) and any((isinstance(x, dict) for x in first_v.values())):
                proto_value['children'] = k
            else:
                proto_value['code'] = k
        elif isinstance(val, str):
            proto_value['name'] = k
        elif isinstance(val, int):
            int_keys.append(k)
    int_keys.sort(key=lambda k: target.get(k, 0))
    proto_value['nslots'] = int_keys[-1]
    m = re.search('(\\w+)\\s*=\\s*\\w+\\[\\w+\\s*\\+\\s*1\\].*?\\n.*?(\\w+)\\s*=\\s*\\1\\[(\\d+)\\]', h_text, re.DOTALL)
    if m and m.group(3) in int_keys:
        proto_value['nups'] = m.group(3)
        int_keys.remove(m.group(3))
    else:
        proto_value['nups'] = int_keys[0]
        int_keys.remove(int_keys[0])
    for k in int_keys:
        if k != proto_value['nslots']:
            proto_value['nparams'] = k
            break
    return proto_value

def extract_layout(ast, target, h_text):
    return (extract_fld(ast), extract_proto(ast, target, h_text))
