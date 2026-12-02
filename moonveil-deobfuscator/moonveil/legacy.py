from builtins import ArithmeticError as arithmeticerror, AttributeError as attributeerror, KeyError as keyerror, RecursionError as recursionerror, TypeError as typeerror, ValueError as valueerror
from . import syntax as ast, luaast as n_value
from .pure import evaluator, env_type, closure_type, builtin_type, unsupported, return_type, table_type, first
errors_value = (unsupported, typeerror, valueerror, arithmeticerror, keyerror, attributeerror, recursionerror)

class helperevaluator(evaluator):

    def __init__(self, budget=250000):
        super().__init__(budget)
        self.sizes = {}
        for name in ('pairs', 'ipairs', 'getmetatable', 'setmetatable', 'newproxy', 'pcall', 'xpcall', 'error', 'assert'):
            self.root.data[name] = builtin_type('unavailable.' + name)
            self.root.get('_ENV')[name] = self.root.data[name]
        self.root.data['coroutine'] = table_type({name: builtin_type('unavailable.coroutine.' + name) for name in ('create', 'yield', 'resume', 'close', 'wrap', 'running', 'status')})
        self.root.get('_ENV')['coroutine'] = self.root.data['coroutine']

    def call(self, fn, args):
        from .core import children
        if isinstance(fn, closure_type):
            ident = id(fn.node)
            if ident not in self.sizes:

                def own_size(node):
                    if isinstance(node, (n_value.anonymousfunction, n_value.localfunction, n_value.function)):
                        return 1
                    return 1 + sum((own_size(c) for _, _, c in children(node)))
                self.sizes[ident] = own_size(fn.node.body)
            if self.sizes[ident] > 1000:
                raise unsupported('large/VM function invocation refused')
        return super().call(fn, args)

def lexical_names(node):
    from .core import children
    names = set()

    def scan(n):
        if isinstance(n, (n_value.anonymousfunction, n_value.function, n_value.localfunction)):
            if isinstance(n, n_value.localfunction) and isinstance(n.name, n_value.name):
                names.add(n.name.id)
            return
        if isinstance(n, n_value.localassign):
            names.update((t.id for t in n.targets if isinstance(t, n_value.name)))
        if isinstance(n, n_value.fornum):
            names.add(n.target.id)
        if isinstance(n, n_value.forin):
            names.update((t.id for t in n.targets if isinstance(t, n_value.name)))
        for _, _, c in children(n):
            scan(c)
    scan(node)
    return names

def recover(tree):
    from .core import children, literal, lua_string, serial
    ev = helperevaluator()
    env = env_type(ev.root)
    discovery_stop = None
    initial_count = 0
    for statement in tree.body.body:
        if isinstance(statement, n_value.returnnode):
            discovery_stop = 'stopped before top-level return'
            break
        try:
            ev.stmt(statement, env)
            initial_count += 1
        except errors_value as e:
            discovery_stop = type(e).__name__ + ': ' + str(e)[:200]
            break
        except return_type:
            discovery_stop = 'stopped at return during initialization'
            break
    results = []
    failures = {}
    attempts = 0

    def rewrite(n, shadow=frozenset()):
        nonlocal attempts
        if isinstance(n, (n_value.anonymousfunction, n_value.localfunction, n_value.function)):
            own = {a.id for a in n.args if isinstance(a, n_value.name)} | lexical_names(n.body)
            shadow = shadow | own
        for k, i, c in list(children(n)):
            v = rewrite(c, shadow)
            if i is None:
                setattr(n, k, v)
            else:
                getattr(n, k)[i] = v
        if not isinstance(n, n_value.call) or not n.args or (not all((literal(a) for a in n.args))) or (not any((isinstance(a, n_value.string) for a in n.args))):
            return n
        if attempts >= 2000:
            return n
        if isinstance(n.func, n_value.name):
            if n.func.id in shadow:
                return n
            try:
                fn = env.get(n.func.id)
            except unsupported:
                return n
            label = n.func.id
        elif isinstance(n.func, n_value.anonymousfunction):
            fn = closure_type(n.func, env)
            label = 'inline_decoder'
        else:
            return n
        if not isinstance(fn, closure_type):
            return n
        attempts += 1
        saved = ev.remaining
        ev.remaining = 250000
        try:
            args = ev.exprs(n.args, env)
            value = first(ev.call(fn, args))
            if isinstance(value, bytes) and len(value) <= 2000000:
                results.append({'method': label, 'expression': ast.to_lua_source(n)[:500], **serial(value)})
                return lua_string(value)
        except errors_value as e:
            msg = type(e).__name__ + ': ' + str(e)[:160]
            failures[msg] = failures.get(msg, 0) + 1
        finally:
            ev.remaining = saved
        return n
    tree = rewrite(tree)
    details = {'adapter': 'legacy-lexical', 'initial_statements_resolved': initial_count, 'initialization_stop': discovery_stop, 'helpers_discovered': sum((isinstance(v, closure_type) for v in env.data.values())), 'decoder_attempts': attempts, 'decoder_failures': failures, 'decoded_calls': len(results)}
    return (tree, results, details)
