"""Command-line entry point for the Funny JVM compiler."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from lexer import LexerError
from .frontend import analyze, tokens
from .jvm import emit_launcher, emit_module
from .tac import dump_ir, lower


RUNTIME = Path(__file__).resolve().parent / "runtime" / "funny-runtime.jar"


def class_name(path, supplied):
    name = supplied if supplied else re.sub(r"[^A-Za-z0-9_$]", "_", path.stem)
    if not supplied and not re.match(r"[A-Za-z_$]", name):
        name = "Funny_" + name
    if not re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", name):
        raise ValueError("Class name must be a simple JVM identifier")
    if name == "ImmutableIntArray":
        raise ValueError("Class name conflicts with the array runtime")
    return name


def emit(directory, name, module, optimize):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}.class"
    path.write_bytes(emit_module(name, module, lower(module, optimize)))
    return path


def argument_values(params, arguments):
    def is_int(value):
        return type(value) is int and -(1 << 31) <= value < (1 << 31)

    if len(params) != len(arguments):
        raise ValueError(f"Expected {len(params)} argument(s), got {len(arguments)}")
    result = []
    for param, raw in zip(params, arguments):
        value = json.loads(raw)
        if param.inferred_type.kind == "int[]" and isinstance(value, list) and all(map(is_int, value)):
            result.append(value)
        elif param.inferred_type.kind == "int" and is_int(value):
            result.append(value)
        else:
            raise ValueError(f"Argument '{param.name}' must be {param.inferred_type.kind} with signed 32-bit integers")
    return result


def run(directory, name, function, arguments):
    launcher = "FunnyLauncher" if name != "FunnyLauncher" else "FunnyLauncherEntry"
    if not RUNTIME.is_file():
        raise ValueError(f"Runtime JAR not found: {RUNTIME}")
    with TemporaryDirectory(prefix="funny-jvm-") as tmp:
        (Path(tmp) / f"{launcher}.class").write_bytes(
            emit_launcher(launcher, name, function, arguments),
        )
        classpath = os.pathsep.join(str(p) for p in (tmp, directory.resolve(), RUNTIME))
        return subprocess.run(["java", "-Xverify:all", "-cp", classpath, launcher], check=False).returncode


def main(argv=None):
    parser = argparse.ArgumentParser(description="Compile Funny directly to JVM class files")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("tokens", "ast", "ir", "check", "compile", "run"):
        sub = commands.add_parser(command)
        sub.add_argument("source", type=Path)
        if command in {"compile", "run"}:
            default_dir = "временный каталог для run" if command == "run" else "текущий каталог"
            sub.add_argument("-d", "--out-dir", type=Path, help=f"Output directory ({default_dir})")
            sub.add_argument("--class-name")
            sub.add_argument("--no-opt", action="store_true")
        if command == "run":
            sub.add_argument("--method", default="main")
            sub.add_argument("--arg", action="append", default=[], help="JSON int or int[]; repeat for each parameter")
    options = parser.parse_args(argv)

    try:
        source = options.source.read_text(encoding="utf-8")
        if options.command == "tokens":
            print(json.dumps([vars(t) for t in tokens(source)], indent=2, ensure_ascii=False))
            return 0
        result = analyze(source)
        if options.command == "ast":
            print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
        if not result.ok:
            for diagnostic in result.errors:
                p = diagnostic.position
                print(f"{options.source}:{p.line}:{p.column}: {diagnostic.code}: {diagnostic.message}",
                      file=sys.stderr)
            return 1
        if options.command == "check":
            print("OK")
        if options.command == "ir":
            print(json.dumps(dump_ir(result.ast), indent=2, ensure_ascii=False))
        if options.command in {"compile", "run"}:
            name = class_name(options.source, options.class_name)
            if options.command == "run":
                method = next((f for f in result.ast.functions if f.name == options.method), None)
                if method is None:
                    raise ValueError(f"No Funny function named '{options.method}'")
                arguments = argument_values(method.params, options.arg)
                if options.out_dir is None:
                    with TemporaryDirectory(prefix="funny-module-") as tmp:
                        path = emit(Path(tmp), name, result.ast, not options.no_opt)
                        return run(path.parent, name, method, arguments)
                path = emit(options.out_dir, name, result.ast, not options.no_opt)
                return run(path.parent, name, method, arguments)
            path = emit(options.out_dir or Path("."), name, result.ast, not options.no_opt)
            print(path)
        return 0
    except (OSError, ValueError, LexerError) as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
