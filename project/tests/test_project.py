import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from project.frontend import analyze, tokens
from project.jvm import emit_launcher, emit_module
from project.tac import dump_ir, lower

PROJECT = Path(__file__).resolve().parents[1]
EXAMPLES = PROJECT / "examples"
RUNTIME = PROJECT / "runtime" / "funny-runtime.jar"

PHASE_NAMES = {
    "lexer": "лексер",
    "parser": "парсер",
    "semantic": "семантический анализ",
}

# Golden results for all valid course fixtures. The inconsistent fixture is checked separately.
GOOD = {
    "good_basic": ("Сложение и умножение", "main", [], "7"),
    "good_parentheses": ("Выражение со скобками", "main", [], "-3"),
    "good_precedence": ("Порядок действий", "main", [], "3"),
    "good_unary": ("Отрицательное число", "main", [], "1"),
    "good_calls_single": ("Вызов функции", "main", [], "5"),
    "good_nested_calls": ("Вызов функции внутри другой", "main", [], "8"),
    "good_multi_return": ("Два результата функции", "main", [], "1"),
    "good_chain_multi": ("Передача двух результатов дальше", "main", [], "9"),
    "good_if_basic": ("Модуль числа", "abs", [-4], "4"),
    "good_nested_if": ("Условие внутри условия", "choose", [3, 2], "3"),
    "good_while_basic": ("Сумма в цикле", "sum", [5], "10"),
    "good_array_head": ("Первый элемент массива", "head", [[6, 8]], "6"),
    "good_arrays_read_copy": ("Чтение из копии массива", "head", [[6, 8]], "6"),
    "good_array_update_nested": ("Две записи в массив", "setdiag", [[8, 7, 6]], "[1, 3, 6]"),
    "good_array_update_sugar": ("Изменение копии массива", "setfirst", [[4, 5]], "[42, 5]"),
    "growarray": ("Рост массива с заполнением нулями", "growarray", [], "[42, 0, 0, 17]"),
    "good_length_bounds": ("Последний элемент массива", "getlast", [[4, 6]], "6"),
    "good_length_sum": ("Сумма первого и последнего элементов", "sum2", [[2, 4, 6]], "8"),
    "good_requires_ensures": ("Функция с условиями входа и выхода", "incpos", [4], "5"),
    "good_invariant_sum": ("Сумма в цикле с инвариантом", "sum", [5], "10"),
    "good_assert_assume": ("Деление с аннотациями", "safe_div", [7, 2], "3"),
    "good_formulas_sorted": ("Проверка порядка элементов", "check_sorted", [[1, 2, 3]], "1"),
    "good_recursion_fact": ("Факториал через рекурсию", "fact", [5], "120"),
    "good_minmax_normalize": ("Минимум и максимум массива", "normalize", [[4, 7, 2]], "[2, 7, 2]"),
}

BAD = {
    "bad_unknown_identifier": ("Неизвестная переменная", "E_UNKNOWN_NAME"),
    "bad_missing_semicolon": ("Пропущена точка с запятой", "E_SYNTAX"),
    "bad_unknown_function": ("Неизвестная функция", "E_UNKNOWN_NAME"),
    "bad_arg_count": ("Неверное число аргументов", "E_ARGUMENT_COUNT"),
    "bad_multi_in_expr": ("Несколько результатов в выражении", "E_MULTI_VALUE"),
    "bad_tuple_mismatch": ("Не совпало число результатов", "E_RESULT_COUNT"),
    "bad_int_condition": ("Число вместо условия", "E_TYPE_MISMATCH"),
    "bad_missing_paren": ("Пропущена закрывающая скобка", "E_SYNTAX"),
    "bad_modify_param": ("Запись в параметр", "E_READ_ONLY"),
    "bad_modify_param_array": ("Запись в массив параметра", "E_READ_ONLY"),
    "bad_index_not_int": ("Индекс массива не целое число", "E_TYPE_MISMATCH"),
    "bad_length_on_int": ("Длина запрошена у числа", "E_TYPE_MISMATCH"),
    "bad_ensures_unknown": ("Неизвестное имя в постусловии", "E_UNKNOWN_NAME"),
    "bad_invariant_undeclared": ("Неизвестное имя в инварианте", "E_UNKNOWN_NAME"),
    "bad_assert_nonpredicate": ("Число вместо условия в assert", "E_TYPE_MISMATCH"),
    "bad_formula_arity": ("Неверное число аргументов формулы", "E_ARGUMENT_COUNT"),
    "bad_arg_mismatch_recursion": ("Лишний аргумент при рекурсии", "E_ARGUMENT_COUNT"),
    "bad_minmax_tuple_use": ("Два результата для одной переменной", "E_RESULT_COUNT"),
    "good_while_nested": ("Изменение параметра внутри цикла", "E_READ_ONLY"),
}


def execute(source, method="main", args=(), optimized=True):
    result = analyze(source)
    if not result.ok:
        raise AssertionError([d.to_dict() for d in result.errors])
    function = next(f for f in result.ast.functions if f.name == method)
    with TemporaryDirectory() as folder:
        directory = Path(folder)
        (directory / "Example.class").write_bytes(
            emit_module("Example", result.ast, lower(result.ast, optimized))
        )
        (directory / "Launcher.class").write_bytes(
            emit_launcher("Launcher", "Example", function, args)
        )
        return subprocess.run(
            ["java", "-Xverify:all", "-cp", os.pathsep.join([folder, str(RUNTIME)]), "Launcher"],
            capture_output=True, text=True, timeout=10,
        )


class ProjectTests(unittest.TestCase):
    titles = {
        "test_cfg_and_local_optimizations": "Ветвление и упрощение инструкций",
        "test_cli_creates_only_module_class_and_runs": "Компиляция и запуск из терминала",
        "test_course_negative_fixtures": "Ошибки в примерах курса",
        "test_course_positive_fixtures_on_jvm": "Запуск примеров курса на JVM",
        "test_empty_array_return_and_ordered_tuple": "Пустой массив и несколько результатов",
        "test_golden_tokens_ast_and_desugaring": "Разбор кода и преобразование записи в массив",
        "test_inferred_array_is_empty_and_update_preserves_alias": "Расширение копии массива",
        "test_jvm_exceptions_survive_dce": "Ошибки при запуске на JVM",
        "test_nested_loops_with_read_only_argument": "Вложенные циклы с локальными счётчиками",
        "test_short_circuit_and_java_int_arithmetic": "Целочисленные вычисления и логические условия",
    }

    def __str__(self):
        return self.titles.get(self._testMethodName, super().__str__())

    def report(self, message):
        # Match unittest's output stream so reports stay beside their test names.
        print(f"\n  {message}", file=sys.stderr, flush=True)

    def assert_jvm_result(self, scenario, result, expected):
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = result.stdout.strip()
        self.assertEqual(actual, expected)
        self.report(f"[OK] {scenario} → {actual} (ожидалось {expected})")

    def test_course_positive_fixtures_on_jvm(self):
        files = {p.stem: p for p in EXAMPLES.rglob("*.funny")}
        self.assertEqual(set(files), set(GOOD) | set(BAD))
        for name, (title, method, args, output) in GOOD.items():
            with self.subTest(name=name):
                result = execute(files[name].read_text(), method, args)
                arguments = ", ".join(map(str, args))
                self.assert_jvm_result(f"{title} ({files[name].name}, {method}({arguments}))", result, output)

    def test_course_negative_fixtures(self):
        for path in sorted(EXAMPLES.rglob("*.funny")):
            if path.stem not in BAD:
                continue
            with self.subTest(name=path.name):
                title, error_code = BAD[path.stem]
                result = analyze(path.read_text())
                self.assertFalse(result.ok)
                self.assertIn(error_code, {d.code for d in result.errors})
                self.report(f"[Ошибка компиляции] {title} ({path.name})")
                for diagnostic in result.errors:
                    self.assertGreaterEqual(diagnostic.position.line, 1)
                    self.assertGreaterEqual(diagnostic.position.column, 1)
                    position = diagnostic.position
                    phase = PHASE_NAMES.get(diagnostic.phase, diagnostic.phase)
                    print(
                        f"    {phase}, строка {position.line}, столбец {position.column} "
                        f"— {diagnostic.code} — {diagnostic.message}",
                        file=sys.stderr,
                    )

    def test_golden_tokens_ast_and_desugaring(self):
        source = "// пояснение\nmake() returns r:int[] { r[3] = 17; }"
        stream = tokens(source)
        self.assertEqual(
            [(t.type, t.value) for t in stream],
            [("IDENT", "make"), ("LPAREN", "("), ("RPAREN", ")"),
             ("RETURNS", "returns"), ("IDENT", "r"), ("COLON", ":"),
             ("INT_TYPE", "int"), ("LBRACKET", "["), ("RBRACKET", "]"),
             ("LBRACE", "{"), ("IDENT", "r"), ("LBRACKET", "["),
             ("INT", "3"), ("RBRACKET", "]"), ("ASSIGN", "="), ("INT", "17"),
             ("SEMICOLON", ";"), ("RBRACE", "}")],
        )
        self.assertEqual((stream[0].line, stream[0].column), (2, 1))
        result = analyze(source)
        self.assertTrue(result.ok)
        function = result.ast.to_dict()["functions"][0]
        self.assertEqual(function["returns"][0]["inferred_type"], "int[]")
        update = next(i for i in lower(result.ast, False)["make"] if i.args[0:1] == ["@with"])
        self.assertEqual(update.args[1], [update.dest, 3, 17])
        self.assertEqual(
            [i.op for i in lower(result.ast, False)["make"]],
            ["label", "call", "call", "return"],
        )
        self.report("[OK] Токены, AST и преобразование записи в массив совпали с эталоном")

    def test_cfg_and_local_optimizations(self):
        source = """main(x:int) returns r:int {
            a = 2 * 3;
            dead = 1 + 2;
            if (x > 0) r = a + 0; else r = x * 1;
        }"""
        result = analyze(source)
        self.assertTrue(result.ok)
        ir = dump_ir(result.ast)["main"]
        self.assertLess(len(ir["after"]), len(ir["before"]))
        self.assertTrue(any(len(b["successors"]) == 2 for b in ir["cfg"]))
        self.assertTrue(any(i["op"] == "copy" and i["args"] == [6] for i in ir["after"]))
        self.report(f"[OK] CFG содержит ветвление, инструкций до и после: {len(ir['before'])} → {len(ir['after'])}")
        for x, expected in [(1, "6"), (-1, "-1")]:
            for optimize in (True, False):
                run = execute(source, args=[x], optimized=optimize)
                mode = "с оптимизацией" if optimize else "без оптимизации"
                self.assert_jvm_result(f"Ветвление main({x}), {mode}", run, expected)

    def test_jvm_exceptions_survive_dce(self):
        for name, body, exception in [
            ("Деление на ноль", "unused = 1 / 0; r = 7;", "ArithmeticException"),
            ("Чтение за границей массива", "a[0] = 1; unused = a[1]; r = 7;", "ArrayIndexOutOfBoundsException"),
            ("Запись по отрицательному индексу", "a[-1] = 1; r = 7;", "ArrayIndexOutOfBoundsException"),
        ]:
            for optimize in (True, False):
                with self.subTest(body=body, optimize=optimize):
                    result = execute("main() returns r:int {" + body + "}", optimized=optimize)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(exception, result.stderr)
                    mode = "с оптимизацией" if optimize else "без оптимизации"
                    detail = next(line.strip() for line in result.stderr.splitlines() if exception in line)
                    detail = detail.removeprefix('Exception in thread "main" ')
                    self.report(f"[Ошибка JVM] {name}, {mode} → {detail}")

    def test_short_circuit_and_java_int_arithmetic(self):
        source = """main() returns r:int {
            if (false and (1 / 0 > 0)) r = 0; else r = (-7 / 2);
            if (true or (1 / 0 > 0)) r = r + (2147483647 + 1);
            if (false -> (1 / 0 > 0)) r = r + 1;
        }"""
        for optimize in (True, False):
            result = execute(source, optimized=optimize)
            mode = "с оптимизацией" if optimize else "без оптимизации"
            self.assert_jvm_result(f"Арифметика JVM и сокращённое вычисление условий, {mode}",
                                   result, "2147483646")

    def test_inferred_array_is_empty_and_update_preserves_alias(self):
        source = """main() returns original:int, expanded:int, gap:int {
            original = length(a);
            a[0] = 42;
            b = a;
            b[3] = 17;
            original = original + length(a);
            expanded = length(b);
            gap = b[2];
        }"""
        result = execute(source)
        self.assert_jvm_result("Длина исходного массива, длина расширенной копии и ноль в пропуске",
                               result, "[1, 4, 0]")

    def test_empty_array_return_and_ordered_tuple(self):
        source = """empty() returns a:int[] {}
        pair() returns a:int, b:int { a = 2; b = 7; }
        main() returns r:int {
            x, y = pair();
            r = 10*x + y + length(empty());
        }"""
        for method, result in [("empty", "[]"), ("pair", "[2, 7]"), ("main", "27")]:
            run = execute(source, method)
            self.assert_jvm_result(f"Возвращаемое значение {method}()", run, result)

    def test_nested_loops_with_read_only_argument(self):
        source = """main(n:int) returns r:int {
            i = n;
            r = 0;
            while (i > 0) {
                j = 2;
                while (j > 0) { r = r + 1; j = j - 1; }
                i = i - 1;
            }
        }"""
        result = execute(source, args=[3])
        self.assert_jvm_result("Вложенный цикл с локальными счётчиками, main(3)", result, "6")

    def test_cli_creates_only_module_class_and_runs(self):
        source = EXAMPLES / "step01/good_basic.funny"
        with TemporaryDirectory() as tmp:
            result = subprocess.run(
                [sys.executable, "-B", "-m", "project", "run", str(source), "-d", tmp],
                cwd=PROJECT.parent, capture_output=True, text=True, timeout=15,
            )
            self.assert_jvm_result("Запуск через CLI", result, "7")
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["good_basic.class"])
            self.assertEqual((Path(tmp) / "good_basic.class").read_bytes()[:4], b"\xca\xfe\xba\xbe")
            self.report("[OK] CLI создал ровно один файл good_basic.class с заголовком JVM")


class TestSection(unittest.TestSuite):
    def __init__(self, title, tests):
        super().__init__(tests)
        self.title = title

    def run(self, result, debug=False):
        if not result.shouldStop:
            print(f"\n=== {self.title} ===", file=sys.stderr, flush=True)
        return super().run(result, debug)


def load_tests(loader, _standard_tests, _pattern):
    course_tests = (
        "test_course_positive_fixtures_on_jvm",
        "test_course_negative_fixtures",
    )
    selected = loader.getTestCaseNames(ProjectTests)
    selected_course = [name for name in course_tests if name in selected]
    additional_tests = [name for name in selected if name not in course_tests]
    return unittest.TestSuite([
        TestSection(title, (ProjectTests(name) for name in names))
        for title, names in [
            ("Примеры из репозитория преподавателя (43 файла)", selected_course),
            ("Наши дополнительные тесты", additional_tests),
        ]
        if names
    ])


if __name__ == "__main__":
    unittest.main()
