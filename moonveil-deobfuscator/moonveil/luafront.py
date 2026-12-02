from builtins import SyntaxError as syntaxerror, ValueError as valueerror
from dataclasses import dataclass
import re


keywords = frozenset('and break do else elseif end false for function goto if in local nil not or repeat return then true until while'.split())
binding = {'or': 1, 'and': 2, '<': 3, '>': 3, '<=': 3, '>=': 3, '~=': 3, '==': 3, '|': 4, '~': 5, '&': 6, '<<': 7, '>>': 7, '..': 8, '+': 9, '-': 9, '*': 10, '/': 10, '//': 10, '%': 10, '^': 12}
right_associative = frozenset(('..', '^'))
number_pattern = re.compile(r'(?:0[xX](?:[0-9a-fA-F](?:_?[0-9a-fA-F])*(?:\.(?!\.)(?:[0-9a-fA-F](?:_?[0-9a-fA-F])*)?)?|\.[0-9a-fA-F](?:_?[0-9a-fA-F])*)(?:[pP][+-]?[0-9](?:_?[0-9])*)?|0[bB][01](?:_?[01])*|(?:[0-9](?:_?[0-9])*(?:\.(?!\.)(?:[0-9](?:_?[0-9])*)?)?|\.[0-9](?:_?[0-9])*)(?:[eE][+-]?[0-9](?:_?[0-9])*)?)')
operators = tuple(sorted(('...', '..=', '//=', '<<', '>>', '==', '~=', '<=', '>=', '+=', '-=', '*=', '/=', '%=', '^=', '::', '//', '..', '->', '+', '-', '*', '/', '%', '^', '#', '&', '|', '~', '<', '>', '=', '(', ')', '{', '}', '[', ']', ';', ':', ',', '.'), key=lambda item: -len(item)))


@dataclass(frozen=True)
class token:
    kind: str
    text: str
    offset: int
    end: int
    line: int
    column: int


class parseerror(syntaxerror):

    def __init__(self, message, item):
        super().__init__(message + ' at line ' + str(item.line) + ', column ' + str(item.column))
        self.offset_value = item.offset
        self.line_value = item.line
        self.column_value = item.column


def lex(source, *, max_tokens=2000000, include_comments=False):
    if not isinstance(source, str):
        raise valueerror('Lua source must be text')
    position, line, column = 0, 1, 1
    result = []
    length = len(source)
    def consume(end):
        nonlocal position, line, column
        text = source[position:end]
        breaks = list(re.finditer(r'\r\n|\n\r|\r|\n', text))
        if breaks:
            line += len(breaks)
            column = len(text) - breaks[-1].end() + 1
        else:
            column += len(text)
        position = end
    def long_end(start):
        match = re.match(r'\[(=*)\[', source[start:])
        if match is None:
            return None
        delimiter = ']' + match[1] + ']'
        end = source.find(delimiter, start + match.end())
        if end < 0:
            raise parseerror('unterminated long literal', token('invalid', '', start, start, line, column))
        return end + len(delimiter)
    while position < length:
        start, firstline, firstcolumn = position, line, column
        current = source[position]
        if current in ' \t\r\n\f\v' or (position == 0 and current == '\ufeff'):
            consume(position + 1)
            continue
        if position == 0 and source.startswith('#!', position):
            end = source.find('\n', position)
            consume(length if end < 0 else end)
            continue
        if source.startswith('--', position):
            end = long_end(position + 2)
            if end is None:
                end = position + 2
                while end < length and source[end] not in '\r\n':
                    end += 1
            if include_comments:
                result.append(token('comment', source[start:end], start, end, firstline, firstcolumn))
            consume(end)
            continue
        kind = None
        if current in ('\"', "'"):
            end = position + 1
            while end < length and source[end] != current:
                if source[end] in '\r\n':
                    raise parseerror('newline in quoted literal', token('invalid', '', end, end, line, column))
                if source[end] == '\\':
                    end += 1
                    if end < length and source[end] == 'z':
                        end += 1
                        while end < length and source[end] in ' \t\r\n\f\v':
                            end += 1
                        continue
                    if source[end:end + 2] in ('\r\n', '\n\r'):
                        end += 1
                end += 1
            if end >= length:
                raise parseerror('unterminated quoted literal', token('invalid', '', start, end, line, column))
            end += 1
            kind = 'string'
        elif current == '[' and (end := long_end(position)) is not None:
            kind = 'string'
        elif current in '0123456789' or (current == '.' and position + 1 < length and source[position + 1] in '0123456789'):
            match = number_pattern.match(source, position)
            if match is None:
                raise parseerror('malformed numeric literal', token('invalid', '', start, start, line, column))
            end = match.end()
            if end < length and (source[end].isalnum() or source[end] == '_'):
                raise parseerror('malformed numeric suffix', token('invalid', '', end, end, line, column))
            kind = 'number'
        elif current.isascii() and (current.isalpha() or current == '_'):
            end = position + 1
            while end < length and source[end].isascii() and (source[end].isalnum() or source[end] == '_'):
                end += 1
            word = source[position:end]
            kind = word if word in keywords else 'identifier'
        else:
            operator = next((item for item in operators if source.startswith(item, position)), None)
            if operator is None:
                raise parseerror('unsupported character ' + repr(current), token('invalid', '', start, start + 1, line, column))
            kind, end = operator, position + len(operator)
        result.append(token(kind, source[start:end], start, end, firstline, firstcolumn))
        if len(result) > max_tokens:
            raise parseerror('token budget exceeded', result[-1])
        consume(end)
    result.append(token('eof', '', length, length, line, column))
    return result


class reader:

    def __init__(self, source, *, max_tokens=2000000, max_depth=256):
        self.tokens = lex(source, max_tokens=max_tokens)
        self.cursor = 0
        self.depth = 0
        self.max_depth = max_depth
        self.loop_depth = 0
        self.vararg = True
        self.counts = {'continue': 0, 'update': 0, 'ifexp': 0}

    @property
    def current(self):
        return self.tokens[self.cursor]

    def peek(self, kind, ahead=0):
        return self.tokens[min(self.cursor + ahead, len(self.tokens) - 1)].kind == kind

    def take(self, kind=None):
        item = self.current
        if kind is not None and item.kind != kind:
            raise parseerror('expected ' + repr(kind) + ', found ' + repr(item.text), item)
        self.cursor += 1
        return item

    def accept(self, kind):
        if self.peek(kind):
            return self.take()
        return None

    def names(self):
        result = [self.take('identifier').text]
        while self.accept(','):
            result.append(self.take('identifier').text)
        return result

    def expressions(self):
        result = [self.expression()]
        while self.accept(','):
            result.append(self.expression())
        return result

    def block(self, stops=frozenset(('eof',))):
        self.depth += 1
        if self.depth > self.max_depth:
            raise parseerror('nesting budget exceeded', self.current)
        result = []
        try:
            while self.current.kind not in stops:
                if self.peek('eof'):
                    raise parseerror('unexpected end of input', self.current)
                statement = self.statement()
                result.append(statement)
                if statement[0] == 'return':
                    while self.accept(';'):
                        pass
                    if self.current.kind not in stops:
                        raise parseerror('return must end its block', self.current)
            return result
        finally:
            self.depth -= 1

    def loop_block(self, stops):
        self.loop_depth += 1
        try:
            return self.block(stops)
        finally:
            self.loop_depth -= 1

    def function(self, method=False):
        self.take('(')
        parameters, variadic = [], False
        if not self.peek(')'):
            while True:
                if self.accept('...'):
                    variadic = True
                    break
                parameters.append(self.take('identifier').text)
                if not self.accept(','):
                    break
        self.take(')')
        previous = self.loop_depth, self.vararg
        self.loop_depth, self.vararg = 0, variadic
        try:
            body = self.block(frozenset(('end',)))
            self.take('end')
        finally:
            self.loop_depth, self.vararg = previous
        return ('function', (['self'] if method else []) + parameters, variadic, body)

    def statement(self):
        kind = self.current.kind
        if self.accept(';'):
            return ('nop',)
        if self.accept('local'):
            if self.accept('function'):
                name = self.take('identifier').text
                return ('localfunc', name, self.function())
            names = self.names()
            return ('local', names, self.expressions() if self.accept('=') else [])
        if self.accept('function'):
            target = ('name', self.take('identifier').text)
            while self.accept('.'):
                target = ('index', target, ('str', repr(self.take('identifier').text)))
            method = bool(self.accept(':'))
            if method:
                target = ('index', target, ('str', repr(self.take('identifier').text)))
            return ('assign', [target], [self.function(method)])
        if self.accept('do'):
            body = self.block(frozenset(('end',)))
            self.take('end')
            return ('do', body)
        if self.accept('if'):
            clauses = []
            while True:
                condition = self.expression()
                self.take('then')
                body = self.block(frozenset(('elseif', 'else', 'end')))
                clauses.append((condition, body))
                if not self.accept('elseif'):
                    break
            otherwise = self.block(frozenset(('end',))) if self.accept('else') else None
            self.take('end')
            return ('if', clauses, otherwise)
        if self.accept('while'):
            condition = self.expression()
            self.take('do')
            body = self.loop_block(frozenset(('end',)))
            self.take('end')
            return ('while', condition, body)
        if self.accept('repeat'):
            body = self.loop_block(frozenset(('until',)))
            self.take('until')
            return ('repeat', body, self.expression())
        if self.accept('for'):
            names = self.names()
            if self.accept('='):
                if len(names) != 1:
                    raise parseerror('numeric loop needs one variable', self.current)
                first = self.expression()
                self.take(',')
                last = self.expression()
                step = self.expression() if self.accept(',') else None
                head = ('fornum', names[0], first, last, step)
            else:
                self.take('in')
                head = ('forin', names, self.expressions())
            self.take('do')
            body = self.loop_block(frozenset(('end',)))
            self.take('end')
            return head + (body,)
        if self.accept('return'):
            terminal = frozenset(('end', 'else', 'elseif', 'until', 'eof', ';'))
            return ('return', [] if self.current.kind in terminal else self.expressions())
        if self.accept('break'):
            if not self.loop_depth:
                raise parseerror('break outside loop', self.tokens[self.cursor - 1])
            return ('break',)
        if self.peek('identifier') and self.current.text == 'continue' and self.tokens[self.cursor + 1].kind not in ('(', '{', 'string', '.', ':', '[', '=', ',', '+=', '-=', '*=', '/=', '//=', '%=', '^=', '..='):
            item = self.take()
            if not self.loop_depth:
                raise parseerror('continue outside loop', item)
            self.counts['continue'] += 1
            return ('continue',)
        if self.accept('goto'):
            return ('goto', self.take('identifier').text)
        if self.accept('::'):
            name = self.take('identifier').text
            self.take('::')
            return ('label', name)
        target = self.expression()
        if self.current.kind in ('+=', '-=', '*=', '/=', '//=', '%=', '^=', '..='):
            operator = self.take().kind[:-1]
            self.validate_target(target)
            self.counts['update'] += 1
            return ('update', target, operator, self.expression())
        if self.peek(',') or self.peek('='):
            targets = [target]
            while self.accept(','):
                targets.append(self.expression())
            for item in targets:
                self.validate_target(item)
            self.take('=')
            return ('assign', targets, self.expressions())
        if target[0] not in ('call', 'mcall'):
            raise parseerror('statement is neither assignment nor call', self.current)
        return ('callstat', target)

    def validate_target(self, expression):
        if expression[0] not in ('name', 'index'):
            raise parseerror('invalid assignment target', self.current)

    def expression(self, minimum=0):
        self.depth += 1
        if self.depth > self.max_depth:
            raise parseerror('expression budget exceeded', self.current)
        try:
            return self.pratt(minimum)
        finally:
            self.depth -= 1

    def pratt(self, minimum):
        item = self.take()
        kind = item.kind
        if kind == 'number':
            result = ('num', item.text)
        elif kind == 'string':
            from .luatext import decode
            try:
                decode(item.text)
            except valueerror as error:
                raise parseerror(str(error), item) from error
            result = ('str', item.text)
        elif kind == 'identifier':
            result = ('name', item.text)
        elif kind in ('nil', 'true', 'false'):
            result = (kind,)
        elif kind == '...':
            if not self.vararg:
                raise parseerror('varargs outside variadic function', item)
            result = ('vararg',)
        elif kind == '(':
            result = ('paren', self.expression())
            self.take(')')
        elif kind == 'function':
            result = self.function()
        elif kind == '{':
            result = self.table_fields()
        elif kind in ('not', '-', '#', '~'):
            result = ('un', kind, self.expression(11))
        elif kind == 'if':
            clauses = []
            while True:
                condition = self.expression()
                self.take('then')
                clauses.append((condition, self.expression()))
                if not self.accept('elseif'):
                    break
            self.take('else')
            result = ('ifexp', clauses, self.expression())
            self.counts['ifexp'] += 1
        else:
            raise parseerror('expected expression, found ' + repr(item.text), item)
        return self.suffix(result, kind, minimum)

    def table_fields(self):
        fields = []
        while not self.peek('}'):
            if self.accept('['):
                key = self.expression()
                self.take(']')
                self.take('=')
                fields.append(('kv', key, self.expression()))
            elif self.peek('identifier') and self.peek('=', 1):
                name = self.take().text
                self.take('=')
                fields.append(('kv', ('str', repr(name)), self.expression()))
            else:
                fields.append(('v', self.expression()))
            if not (self.accept(',') or self.accept(';')):
                break
        self.take('}')
        return ('table', fields)


    def suffix(self, result, kind, minimum):
        postfix_allowed = kind in ('identifier', '(')
        while True:
            if postfix_allowed and self.peek('.'):
                self.take()
                result = ('index', result, ('str', repr(self.take('identifier').text)))
                continue
            if postfix_allowed and self.accept('['):
                key = self.expression()
                self.take(']')
                result = ('index', result, key)
                continue
            if postfix_allowed and self.accept(':'):
                name = self.take('identifier').text
                result = ('mcall', result, name, self.arguments())
                continue
            if postfix_allowed and self.current.kind in ('(', '{', 'string'):
                result = ('call', result, self.arguments())
                continue
            operator = self.current.kind
            priority = binding.get(operator, -1)
            if priority < minimum:
                break
            self.take()
            right = self.expression(priority if operator in right_associative else priority + 1)
            result = ('bin', operator, result, right)
        return result

    def arguments(self):
        if self.accept('('):
            result = [] if self.peek(')') else self.expressions()
            self.take(')')
            return result
        if self.peek('string'):
            item = self.take()
            from .luatext import decode
            decode(item.text)
            return [('str', item.text)]
        if self.accept('{'):
            return [self.table_fields()]
        raise parseerror('expected call arguments', self.current)


def parse(source, **limits):
    parser = reader(source, **limits)
    return parser.block()


def valid(source):
    from builtins import RecursionError as recursionerror
    try:
        parse(source)
        return True
    except (syntaxerror, valueerror, recursionerror):
        return False


def unparen(expression):
    while expression and expression[0] == 'paren':
        expression = expression[1]
    return expression
