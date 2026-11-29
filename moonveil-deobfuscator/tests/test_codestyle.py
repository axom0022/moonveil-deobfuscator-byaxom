import ast
import io
from pathlib import Path as path
import tokenize
import unittest


class codestyletests(unittest.TestCase):
    def sources(self):
        root = path(__file__).resolve().parents[1]
        return sorted(root.rglob('*.py'))

    def test_no_python_comments(self):
        for source in self.sources():
            tokens = tokenize.generate_tokens(io.StringIO(source.read_text()).readline)
            self.assertEqual([token.string for token in tokens if token.type == tokenize.COMMENT], [], str(source))

    def test_no_python_docstrings(self):
        for source in self.sources():
            for node in ast.walk(ast.parse(source.read_text())):
                if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    self.assertIsNone(ast.get_docstring(node, clean=False), str(source))

    def test_lowercase_python_bindings(self):
        for source in self.sources():
            for node in ast.walk(ast.parse(source.read_text())):
                names = []
                if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    names.append(node.name)
                if isinstance(node, ast.Name):
                    names.append(node.id)
                if isinstance(node, ast.arg):
                    names.append(node.arg)
                if isinstance(node, ast.ExceptHandler) and node.name:
                    names.append(node.name)
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    names.extend(alias.asname or alias.name.split('.')[0] for alias in node.names)
                if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
                    names.append(node.attr)
                for name in names:
                    self.assertEqual(name, name.lower(), str(source) + ': ' + name)
