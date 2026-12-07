"""Course dialect of Funny over the existing automata, parser and AST."""

from functools import lru_cache

import ast_nodes as ast
from automata import build_combined_nfa, nfa_to_dfa, complete_dfa, trim_unreachable, hopcroft_minimize
from lexer import LexerError, tokenize
from lexer_spec import ALPHABET, RULES
from parser import Parser, ParseError
from semantic import Analyzer, AnalysisResult, Diagnostic, Scope, Type, INT, ARRAY, BOOL, ERROR


@lru_cache(maxsize=1)
def grammar_dfa():
    alphabet = (*ALPHABET, "→")
    rules = [
        (name, r"[A-Za-z][A-Za-z0-9_]*" if name == "IDENT" else pattern, skip)
        for name, pattern, skip in RULES if name not in {"FUNCTION", "LENGTH", "BOOL_TYPE"}
    ]
    rules += [("FORMULA", "=>", False), ("IMPLIES", "→", False)]
    dfa = nfa_to_dfa(build_combined_nfa(rules), alphabet)
    return hopcroft_minimize(trim_unreachable(complete_dfa(dfa)))


def tokens(source):
    # Remove comments without altering line or column positions, including Unicode comments.
    lines = []
    for line in source.split("\n"):
        body, marker, comment = line.partition("//")
        lines.append(body + " " * (len(marker) + len(comment)))
    return tokenize("\n".join(lines), dfa=grammar_dfa())


class FunnyParser(Parser):
    def parse_type(self):
        token = self._expect("INT_TYPE")
        if self._match("LBRACKET"):
            self._expect("RBRACKET")
            return ast.TypeArray(position=self._position(token))
        return ast.TypeInt(position=self._position(token))

    def parse(self):
        module = ast.Module()
        if not self.tokens:
            return module, [ParseError("empty input")]

        while not self._at_end():
            start = self.pos
            try:
                # The header is shared. The token following ')' determines the declaration.
                name = self._expect("IDENT")
                self._expect("LPAREN")
                params = self.parse_params()
                self._expect("RPAREN")
                if self._match("FORMULA"):
                    body = self.parse_predicate()
                    self._match("SEMICOLON")
                    module.formulas.append(ast.Formula(
                        name=name.value, params=params, body=body, position=self._position(name),
                    ))
                else:
                    self.pos = start
                    module.functions.append(self.parse_function_signature())
            except ParseError as error:
                self.errors.append(error)
                if self.pos == start:
                    self._advance()
                self._synchronize()
        return module, self.errors


class FunnyAnalyzer(Analyzer):
    def analyze(self, module):
        declarations = sorted(module.functions + module.formulas, key=lambda n: n.position.offset)
        for decl in declarations:
            params = tuple(self.declared_type(p) for p in decl.params)
            is_function = isinstance(decl, ast.Function)
            results = tuple(self.declared_type(r) for r in decl.returns) if is_function else (BOOL,)
            if decl.name == "length":
                self.error(decl, "E_RESERVED_NAME", "'length' is a built-in function")
            if len(params) > 255:
                self.error(decl, "E_PARAMETER_LIMIT", "A JVM static method can have at most 255 parameters")
            if len(results) > 1 and any(result != INT for result in results):
                self.error(decl, "E_RETURN_ABI", "Multiple results must be int for the JVM int[] ABI")
            self.define(self.globals, decl, Type("func", params, results),
                        "function" if is_function else "formula")

        for decl in declarations:
            scope = Scope(self.globals)
            for param in decl.params:
                self.define(scope, param, self.declared_type(param), "parameter")
            if isinstance(decl, ast.Formula):
                self.predicate(decl.body, scope, "Formula body")
                continue
            if decl.requires:
                self.predicate(decl.requires, scope, "requires")
            for result in decl.returns:
                self.define(scope, result, self.declared_type(result), "return")
            if decl.ensures:
                self.predicate(decl.ensures, scope, "ensures")
            self.function_scope = scope
            self.locals = {local.name: local for local in decl.uses}
            for local in decl.uses:
                typ = self.declared_type(local) if local.type is not None else Type("unknown")
                self.define(scope, local, typ, "local")
            self.infer_locals(decl.body, scope)
            self.statement(decl.body, scope)
            for local in self.locals.values():
                if local.inferred_type == Type("unknown"):
                    self.error(local, "E_CANNOT_INFER", f"Cannot infer type of '{local.name}'")
            # Store inferred locals in the same AST field as explicit local declarations.
            decl.uses.extend(local for local in self.locals.values() if local not in decl.uses)
        return AnalysisResult(module, self.errors, self.symbols)

    def infer_locals(self, body, scope):
        """Discover local types before checking reads, including initially empty arrays."""
        pending = {}

        def collect(node):
            if isinstance(node, ast.Assign):
                for index, target in enumerate(node.targets):
                    variable = target.array if isinstance(target, ast.ArrayAccess) else target
                    symbol = scope.symbols.get(variable.name)
                    if symbol is None or symbol.type == Type("unknown"):
                        pending.setdefault(variable.name, (variable, target, node.value, index))
            elif isinstance(node, ast.Block):
                for stmt in node.stmts:
                    collect(stmt)
            elif isinstance(node, ast.If):
                collect(node.then_branch)
                if node.else_branch is not None:
                    collect(node.else_branch)
            elif isinstance(node, ast.While):
                collect(node.body)

        def result_type(value, index):
            if isinstance(value, ast.FunctionCall) and value.name != "length":
                symbol = scope.lookup(value.name)
                if symbol and symbol.kind == "function" and index < len(symbol.type.results):
                    return symbol.type.results[index]
            if isinstance(value, ast.Var):
                symbol = scope.symbols.get(value.name)
                return symbol.type if symbol else None
            if isinstance(value, (ast.IntLit, ast.BinOp, ast.UnOp, ast.ArrayAccess)):
                return INT
            if isinstance(value, ast.FunctionCall) and value.name == "length":
                return INT
            return None

        collect(body)
        while pending:
            progress = False
            for name, (variable, target, value, index) in list(pending.items()):
                typ = ARRAY if isinstance(target, ast.ArrayAccess) else result_type(value, index)
                if typ not in (INT, ARRAY):
                    continue
                if name in self.locals:
                    scope.symbols[name].type = typ
                    self.locals[name].inferred_type = typ
                else:
                    local = ast.VarDef(name=name, position=variable.position)
                    self.define(scope, local, typ, "local")
                    self.locals[name] = local
                del pending[name]
                progress = True
            if not progress:
                break

    def predicate(self, node, scope, context):
        self.expect(node, self.expr(node, scope, predicate=True), BOOL, context)

    def expr(self, node, scope, allow_tuple=False, *, predicate=None):
        previous = getattr(self, "in_predicate", False)
        if predicate is not None:
            self.in_predicate = predicate
        try:
            return super().expr(node, scope, allow_tuple)
        finally:
            self.in_predicate = previous

    def _expr(self, node, scope):
        if isinstance(node, ast.Var):
            symbol = scope.lookup(node.name)
            if symbol and symbol.type == Type("unknown"):
                self.error(node, "E_CANNOT_INFER", f"Type of '{node.name}' is unknown at this use")
                return ERROR
        if isinstance(node, ast.Comparison):
            left, right = self.expr(node.left, scope), self.expr(node.right, scope)
            a = self.expect(node.left, left, INT, "Comparison operand")
            b = self.expect(node.right, right, INT, "Comparison operand")
            return BOOL if a and b else ERROR
        if isinstance(node, ast.Quantifier):
            if not self.in_predicate:
                self.error(node, "E_PREDICATE_ONLY", "Quantifiers are only allowed in annotations and formulas")
            return super()._expr(node, scope)
        if isinstance(node, ast.FunctionCall):
            if node.name == "length":
                types = [self.expr(arg, scope) for arg in node.args]
                if len(types) != 1:
                    self.error(node, "E_ARGUMENT_COUNT", "'length' takes one argument")
                    return ERROR
                return INT if self.expect(node.args[0], types[0], ARRAY, "length argument") else ERROR
            symbol = scope.lookup(node.name)
            if symbol and symbol.kind == "formula" and not self.in_predicate:
                self.error(node, "E_PREDICATE_ONLY", "A formula is only allowed in a predicate")
                return ERROR
        return super()._expr(node, scope)

    def target(self, node, typ, scope):
        is_element = isinstance(node, ast.ArrayAccess)
        variable = node.array if is_element else node
        wanted = ARRAY if is_element else typ
        symbol = self.function_scope.symbols.get(variable.name)
        if symbol is None:
            if wanted not in (INT, ARRAY):
                return
            local = ast.VarDef(name=variable.name, position=variable.position)
            self.define(self.function_scope, local, wanted, "local")
            self.locals[local.name] = local
            symbol = self.function_scope.symbols[local.name]
        elif symbol.kind == "parameter":
            self.error(variable, "E_READ_ONLY", f"Parameter '{variable.name}' is read-only")
        if symbol.type == Type("unknown") and wanted in (INT, ARRAY):
            symbol.type = wanted
            self.locals[variable.name].inferred_type = wanted
        variable.symbol_id = symbol.id
        variable.inferred_type = symbol.type
        if is_element:
            self.expect(variable, symbol.type, ARRAY, "Array update")
            self.expect(node.index, self.expr(node.index, scope), INT, "Array index")
            node.inferred_type = INT
        self.expect(node, typ, INT if is_element else symbol.type, "Assignment")

    def statement(self, node, scope):
        if isinstance(node, ast.Assign):
            typ = self.expr(node.value, scope, allow_tuple=True)
            values = typ.results if typ.kind == "tuple" else (typ,)
            if typ != ERROR and len(values) != len(node.targets):
                self.error(node, "E_RESULT_COUNT",
                           f"Assignment expects {len(node.targets)} values, got {len(values)}")
            if len(node.targets) > 1 and any(not isinstance(t, ast.Var) for t in node.targets):
                self.error(node, "E_TUPLE_TARGET", "Tuple targets must be variables")
            for target, value in zip(node.targets, values):
                if value == BOOL:
                    self.error(target, "E_TYPE_MISMATCH", "Funny variables store int or int[]")
                else:
                    self.target(target, value, scope)
        elif isinstance(node, ast.While):
            self.expect(node.condition, self.expr(node.condition, scope), BOOL, "while condition")
            if node.invariant:
                self.predicate(node.invariant, scope, "Loop invariant")
            self.statement(node.body, scope)
        elif isinstance(node, (ast.Assert, ast.Assume)):
            self.predicate(node.predicate, scope, type(node).__name__)
        else:
            super().statement(node, scope)


def analyze(source):
    try:
        stream = tokens(source)
    except LexerError as exc:
        pos = ast.Position(exc.line, exc.column, exc.offset)
        return AnalysisResult(ast.Module(), [Diagnostic("lexer", "E_LEXER", exc.message, pos)], [])
    module, errors = FunnyParser(stream).parse()
    if not errors:
        return FunnyAnalyzer().analyze(module)
    eof = ast.Position(source.count("\n") + 1, len(source.rsplit("\n", 1)[-1]) + 1, len(source))
    return AnalysisResult(module, [
        Diagnostic("parser", "E_SYNTAX", err.message, FunnyParser._position(err.token) if err.token else eof)
        for err in errors
    ], [])
