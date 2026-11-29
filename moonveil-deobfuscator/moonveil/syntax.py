from builtins import Exception as exception, SyntaxError as syntaxerror
from luaparser import ast, astnodes as n_value, printers
from tree_sitter import Language as language, Parser as parser_value
import tree_sitter_luau

def parse(source):
    from .core import normalize, children
    source = normalize(source)
    prefix = '__moonveil_adapter_'
    while prefix in source:
        prefix += 'x'
    src = source.encode('utf-8')
    parser = parser_value(language(tree_sitter_luau.language()))
    cst = parser.parse(src)
    if cst.root_node.has_error:
        try:
            plain = ast.parse(source)
            plain._continue_count = 0
            plain._compound_count = 0
            plain._ifexpr_count = 0
            return plain
        except exception:
            pass
        stack = [cst.root_node]
        while stack:
            n = stack.pop()
            if n.is_error or n.is_missing:
                raise syntaxerror('Luau syntax at byte ' + str(n.start_byte))
            stack.extend(reversed(n.children))
        raise syntaxerror('Luau syntax error')
    counts = {'continue': 0, 'compound': 0, 'ifexpr': 0}
    ops = {}

    def marker(name):
        return (prefix + name + '__').encode()

    def lazy(cond, yes, no):
        return marker('ifexpr') + b'(' + cond + b', ' + yes + b', ' + no + b')'

    def render(n):
        if n.type == 'continue_statement':
            counts['continue'] += 1
            return marker('continue') + b'()'
        if n.type == 'update_statement':
            counts['compound'] += 1
            lhs = n.named_children[0]
            rhs = n.named_children[-1]
            op = next((c.type[:-1] for c in n.children if c.type.endswith('=') and c.type != '='), None)
            if op not in ('+', '-', '*', '/', '//', '%', '^', '..'):
                raise syntaxerror('unsupported update operator')
            name = 'update' + str(len(ops))
            ops[prefix + name + '__'] = op
            return marker(name) + b'(' + render(lhs) + b', ' + render(rhs) + b')'
        if n.type == 'if_expression':
            counts['ifexpr'] += 1
            condition = n.child_by_field_name('condition')
            yes = n.child_by_field_name('consequence')
            clauses = [c for c in n.named_children if c.type in ('elseif_clause', 'else_clause')]
            if not clauses or clauses[-1].type != 'else_clause':
                raise syntaxerror('if expression requires else')
            no = render(clauses[-1].child_by_field_name('consequence'))
            for clause in reversed(clauses[:-1]):
                no = lazy(render(clause.child_by_field_name('condition')), render(clause.child_by_field_name('consequence')), no)
            return lazy(render(condition), render(yes), no)
        out = []
        pos = n.start_byte
        for c in n.named_children:
            out.append(src[pos:c.start_byte])
            out.append(render(c))
            pos = c.end_byte
        out.append(src[pos:n.end_byte])
        return b''.join(out)
    adapted = render(cst.root_node).decode('utf-8')
    tree = ast.parse(adapted)

    def restore(node):
        for k, i, c in list(children(node)):
            value = restore(c)
            if i is None:
                setattr(node, k, value)
            else:
                getattr(node, k)[i] = value
        if isinstance(node, n_value.Call) and isinstance(node.func, n_value.Name):
            name = node.func.id
            if name == prefix + 'continue__' and (not node.args):
                node._luau_continue = True
            elif name == prefix + 'ifexpr__' and len(node.args) == 3:
                node._luau_ifexpr = True
            elif name in ops and len(node.args) == 2:
                result = n_value.Assign(targets=[node.args[0]], values=[node.args[1]])
                result._compound_op = ops[name]
                result.comments = node.comments
                result._first_token = node.first_token
                result._last_token = node.last_token
                return result
        return node
    tree = restore(tree)
    tree._continue_count = counts['continue']
    tree._compound_count = counts['compound']
    tree._ifexpr_count = counts['ifexpr']
    return tree

class output_type(printers.LuaOutputVisitor):

    def do_visit(self, node):
        if getattr(node, '_luau_continue', False):
            text = 'continue'
        elif getattr(node, '_luau_ifexpr', False):
            text = '(if ' + self.do_visit(node.args[0]) + ' then ' + self.do_visit(node.args[1]) + ' else ' + self.do_visit(node.args[2]) + ')'
        elif getattr(node, '_compound_op', None):
            text = self.do_visit(node.targets[0]) + ' ' + node._compound_op + '= ' + self.do_visit(node.values[0])
        else:
            return super().do_visit(node)
        if node.comments:
            text = '\n'.join((c.s for c in node.comments)) + '\n' + text
        return text

def to_source(tree):
    import sys
    previous = sys.getrecursionlimit()
    try:
        if previous < 4000:
            sys.setrecursionlimit(4000)
        return output_type(indent_size=4).do_visit(tree)
    finally:
        if previous < 4000:
            sys.setrecursionlimit(previous)
