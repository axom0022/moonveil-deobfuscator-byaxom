from builtins import ValueError as valueerror
import ast, importlib, math, os, subprocess, sys, unittest
from pathlib import Path as path_value
from moonveil.luafront import lex, parse, parseerror
from moonveil.luair import parse as parse_lowered
from moonveil.luaruntime import make_interp, scope_type, returnex, luaerror
from moonveil.luatext import decode, escaped
from moonveil.luanumber import pyval
from moonveil.pretty import block
from moonveil.syntax import parse as parse_objects, to_source


class firstpartyluatests(unittest.TestCase):

    def evaluate(self, source, lowered=False):
        runtime = make_interp()
        try:
            runtime.block((parse_lowered if lowered else parse)(source), scope_type())
        except returnex as result:
            return result.v
        return []

    def test_language_components_have_no_vendor_or_external_parser_imports(self):
        for name in ('luafront', 'luair', 'luadecoder', 'luanumber', 'luaast', 'luaemit', 'luaruntime', 'luastring', 'luatext', 'syntax', 'pretty', 'luaopt', 'vmrecognize', 'vmconstraints', 'vmmemo', 'vmfront', 'vmtrace', 'vmlayout', 'vmimage', 'vmclassify', 'vmcode'):
            module = importlib.import_module('moonveil.' + name)
            tree = ast.parse(path_value(module.__file__).read_text())
            for node in ast.walk(tree):
                imports = [node.module or ''] if isinstance(node, ast.ImportFrom) else [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
                self.assertFalse(any(any(part in item for part in ('vendor', 'luaparser', 'tree_sitter')) for item in imports), name)

    def test_project_has_no_external_python_dependencies(self):
        root = path_value(__file__).resolve().parents[1]
        for source in root.rglob('*.py'):
            for node in ast.walk(ast.parse(source.read_text())):
                if isinstance(node, ast.Import):
                    modules = [alias.name.split('.')[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    modules = [(node.module or '').split('.')[0]]
                else:
                    continue
                for module in modules:
                    self.assertTrue(module in sys.stdlib_module_names or module in ('moonveil', 'callbackmodel') or module.startswith('test_'), str(source) + ': ' + module)

    def test_no_adapted_backend_files_remain_in_distribution(self):
        root = path_value(__file__).resolve().parents[1]
        self.assertFalse((root / 'moonveil' / 'vendor').exists())
        self.assertFalse(list(root.rglob('THIRD_PARTY.md')))

    def test_runs_without_site_packages(self):
        command = 'import moonveil,importlib,pkgutil;[importlib.import_module(m.name) for m in pkgutil.walk_packages(moonveil.__path__,moonveil.__name__+".")];from moonveil.syntax import parse,to_source;assert "return" in to_source(parse("return 2+3"))'
        result = subprocess.run([sys.executable, '-S', '-c', command], cwd=path_value(__file__).resolve().parents[1], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_comment_spans_and_string_contents(self):
        source = '-- header\nlocal s="-- not comment" --[=[ long\ncomment ]=]\nreturn s'
        comments = [item.text for item in lex(source, include_comments=True) if item.kind == 'comment']
        self.assertEqual(comments, ['-- header', '--[=[ long\ncomment ]=]'])
        self.assertEqual(self.evaluate(source), [b'-- not comment'])

    def test_all_bytes_quote_roundtrip(self):
        data = bytes(range(256))
        self.assertEqual(decode(escaped(data)), data)
        self.assertEqual(self.evaluate('return ' + escaped(data)), [data])

    def test_decimal_escape_boundary(self):
        self.assertEqual(self.evaluate('return "\\00123"'), [b'\x0123'])
        self.assertEqual(decode(escaped(b'\x00123')), b'\x00123')

    def test_long_literal_delimiter_and_initial_newline(self):
        self.assertEqual(self.evaluate('return [==[\nhello ]=] world]==]'), [b'hello ]=] world'])

    def test_bad_literals_are_refused(self):
        for source in ('return "\\999"', 'return "\\xG0"', 'return [=[missing', 'return "unterminated', 'return 0x', 'return 0b2', 'return 12e+', 'return 1abc'):
            with self.subTest(source=source), self.assertRaises((parseerror, valueerror)):
                parse(source)

    def test_numeric_spellings(self):
        self.assertEqual([pyval(item) for item in ('0xff', '0b1010', '1_000', '.5', '0x1.8p+1', '3e-2')], [255, 10, 1000, .5, 3, .03])

    def test_concat_not_decimal_point(self):
        self.assertEqual(self.evaluate('return 1..2'), [b'12'])

    def test_precedence_and_right_associativity(self):
        self.assertEqual(self.evaluate('return -2^2,2^-2,2^3^2,1+2*3,1<<2+1'), [-4, .25, 512, 7, 8])

    def test_vararg_expansion_only_in_tail(self):
        source = 'local function f()return 1,nil,3 end local function g(...)return select("#",...),... end return g(f(),9,f())'
        self.assertEqual(self.evaluate(source), [5, 1, 9, 1, None, 3])

    def test_parentheses_truncate_multiple_returns(self):
        self.assertEqual(self.evaluate('local function f()return 1,2 end return (f()),f()'), [1, 1, 2])

    def test_table_tail_keeps_nil_holes(self):
        self.assertEqual(self.evaluate('local function f()return 1,nil,3 end local t={9,f()} return t[1],t[2],t[3],t[4]'), [9, 1, None, 3])

    def test_boolean_keys_do_not_alias_integers(self):
        self.assertEqual(self.evaluate('local t={[true]=1,[1]=2,[false]=3,[0]=4} return t[true],t[1],t[false],t[0]'), [1, 2, 3, 4])

    def test_simultaneous_assignment_preserves_old_lvalue(self):
        self.assertEqual(self.evaluate('local i=1 local a={} i,a[i]=2,8 return i,a[1],a[2]'), [2, 8, None])

    def test_update_lvalue_evaluated_once_even_if_rhs_rebinds_base(self):
        source = 'local t={10};local old=t;local n=0;local function k()n+=1 return 1 end;local function g()t={99} return 5 end;t[k()]+=g();return old[1],t[1],n'
        self.assertEqual(self.evaluate(source), [15, 99, 1])
        self.assertEqual(self.evaluate(source, lowered=True), [15, 99, 1])

    def test_update_lowering_avoids_existing_names(self):
        source = 'local __mv_update_1=7 local t={2} t[1]+=3 return t[1],__mv_update_1'
        self.assertEqual(self.evaluate(source, lowered=True), [5, 7])

    def test_repeat_condition_can_read_iteration_local(self):
        self.assertEqual(self.evaluate('local n=0 repeat local stop=n>=2 n+=1 continue until stop return n'), [3])

    def test_closures_share_captured_state(self):
        source = 'local x=1 local function f()x+=1 return x end local function g()return x end return f(),g(),f()'
        self.assertEqual(self.evaluate(source), [2, 2, 3])

    def test_generalized_table_iteration(self):
        self.assertEqual(self.evaluate('local total=0 for k,v in {2,3,4} do total+=v end return total'), [9])

    def test_generalized_iteration_honors_iter_metamethod(self):
        source = 'local calls=0 local t=setmetatable({},{__iter=function(self) calls+=1 local n=0 return function() n+=1 if n<=3 then return n,n*2 end end end}) local total=0 for k,v in t do total+=v end return total,calls'
        self.assertEqual(self.evaluate(source), [12, 1])

    def test_method_declaration_binds_self(self):
        self.assertEqual(self.evaluate('local t={x=4} function t:add(y)return self.x+y end return t:add(5)'), [9])

    def test_metatable_reads_and_writes(self):
        source = 'local backing={} local t=setmetatable({},{__index=backing,__newindex=backing}) t.x=7 return t.x,backing.x'
        self.assertEqual(self.evaluate(source), [7, 7])

    def test_protected_call_catches_lua_errors(self):
        self.assertEqual(self.evaluate('return pcall(function()error("no")end)'), [False, b'no'])

    def test_calls_and_strings_have_lua_truthiness(self):
        self.assertEqual(self.evaluate('return 0 and 8,"" and 9,false or 2'), [8, 9, 2])

    def test_sugar_call_result_owns_following_suffix(self):
        source = 'local function f(t)return {t[1]+1}end return f{3}[1]'
        self.assertEqual(self.evaluate(source), [4])

    def test_invalid_assignment_and_function_scope_control(self):
        for source in ('1=2', 'f()=3', 'return 1 return 2', 'break', 'continue', 'while true do local function f()break end end', 'local function f()return ... end', 'return 1(2)'):
            with self.subTest(source=source), self.assertRaises(parseerror):
                parse(source)

    def test_contextual_continue_identifier(self):
        self.assertEqual(self.evaluate('local continue=function()return 4 end return continue()'), [4])

    def test_token_and_nesting_limits(self):
        with self.assertRaises(parseerror):
            lex('return 1+2', max_tokens=2)
        with self.assertRaises(parseerror):
            parse('return ' + '(' * 30 + '1' + ')' * 30, max_depth=10)

    def test_diagnostics_have_source_location(self):
        try:
            parse('local a=1\nlocal = 3')
        except parseerror as error:
            self.assertEqual(error.line_value, 2)
            self.assertGreater(error.column_value, 1)
        else:
            self.fail('expected a parser diagnostic')

    def test_emit_parse_is_stable_for_luau_expressions(self):
        source = 'local x=if a then false elseif b then 2 else 3;local t={x};t[1]+=4;while a do continue end'
        first = block(parse(source))
        self.assertEqual(block(parse(first)), first)
        objects = to_source(parse_objects(source))
        self.assertEqual(to_source(parse_objects(objects)), objects)

    def test_legacy_decoder_fold_callback_contract(self):
        from moonveil.luadecoder import mk, xdec
        encoded = xdec(b'hello', b'key')
        call = ('call', ('name', 'decode'), [('str', escaped(encoded)), ('str', escaped(b'key'))])
        result = mk('decode')(call)
        self.assertEqual(result[0], 'str')
        self.assertEqual(decode(result[1]), b'hello')

    def test_decoder_fold_does_not_evaluate_dynamic_arguments(self):
        from moonveil.luadecoder import mk
        call = ('call', ('name', 'decode'), [('call', ('name', 'external'), []), ('str', "'key'")])
        self.assertIs(mk('decode')(call), call)

    def test_decoder_fold_preserves_other_calls(self):
        from moonveil.luadecoder import mk
        call = ('call', ('name', 'other'), [('str', "'hello'"), ('str', "'key'")])
        self.assertIs(mk('decode')(call), call)

    def test_public_frontend_corpus(self):
        roots = [os.environ.get('MOONVEIL_ALL_SAMPLES'), os.environ.get('MOONVEIL_REWRITE_SAMPLES')]
        paths = [path for root in roots if root for path in path_value(root).rglob('*.lua')]
        if not paths:
            self.skipTest('optional public frontend fixtures not configured')
        for path in paths:
            with self.subTest(path=str(path)):
                source = block(parse(path.read_text()))
                self.assertEqual(block(parse(source)), source)
                parse_objects(source)


if __name__ == '__main__':
    unittest.main()
