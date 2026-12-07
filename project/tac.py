"""Lower checked AST to TAC and apply JVM-safe optimizations."""

from dataclasses import asdict
import operator

import ast_nodes as ast
from ir import Generator, Instruction, build_cfg, defs_of, uses_of, var_name


def int32(value):
    return ((value + (1 << 31)) % (1 << 32)) - (1 << 31)


class Lowering(Generator):
    def expr(self, node):
        if isinstance(node, ast.IntLit):
            return int32(node.value)
        if isinstance(node, ast.LogicalOp):
            left = self.expr(node.left)
            yes, no, end = self.l(), self.l(), self.l()
            dest = self.t()
            self.emit("branch", left, yes, no)
            self.emit("label", yes)
            self.emit("copy", True if node.op == "or" else self.expr(node.right), dest=dest)
            self.emit("jump", end)
            self.emit("label", no)
            self.emit("copy", self.expr(node.right) if node.op == "or" else node.op == "->", dest=dest)
            self.emit("label", end)
            return dest
        return super().expr(node)

    def stmt(self, node):
        if isinstance(node, (ast.Assert, ast.Assume)):
            return
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.ArrayAccess):
            target = node.targets[0]
            base = self.expr(target.array)
            index = self.expr(target.index)
            value = self.expr(node.value)
            self.emit("call", "@with", [base, index, value], dest=base)
            return
        super().stmt(node)

    def function(self, function):
        self.emit("label", self.l())
        for var in function.returns + function.uses:
            if var.inferred_type.kind == "int[]":
                self.emit("call", "@empty", [], dest=var_name(var))
        self.stmt(function.body)
        self.emit("return", *(var_name(v) for v in function.returns))
        return self.code


ARITHMETIC = {"+": operator.add, "-": operator.sub, "*": operator.mul}
COMPARE = {"==": operator.eq, "!=": operator.ne, "<": operator.lt, ">": operator.gt,
           "<=": operator.le, ">=": operator.ge}


def pure_replacement(ins, constants):
    def value(arg):
        return constants.get(arg, arg)

    if ins.op == "copy":
        return Instruction("copy", [value(ins.args[0])], ins.dest)
    if ins.op == "un":
        op, arg = ins.args
        arg = value(arg)
        if isinstance(arg, int):
            return Instruction("copy", [not arg if op == "not" else int32(-arg)], ins.dest)
        return Instruction("un", [op, arg], ins.dest)
    if ins.op != "bin":
        return ins
    left, op, right = ins.args
    left, right = value(left), value(right)
    if isinstance(left, int) and isinstance(right, int):
        if op in ARITHMETIC:
            result = int32(ARITHMETIC[op](left, right))
        elif op in COMPARE:
            result = COMPARE[op](left, right)
        elif op == "/" and right != 0:
            quotient = abs(left) // abs(right)
            result = int32(-quotient if (left < 0) != (right < 0) else quotient)
        else:
            return Instruction("bin", [left, op, right], ins.dest)
        return Instruction("copy", [result], ins.dest)
    if (op in {"+", "-"} and right == 0) or (op in {"*", "/"} and right == 1):
        return Instruction("copy", [left], ins.dest)
    if (op == "+" and left == 0) or (op == "*" and left == 1):
        return Instruction("copy", [right], ins.dest)
    return Instruction("bin", [left, op, right], ins.dest)


def optimize(code):
    folded = []
    for block in build_cfg(code):
        constants = {}
        for ins in block.instructions:
            ins = pure_replacement(ins, constants)
            folded.append(ins)
            for dest in defs_of(ins):
                constants.pop(dest, None)
            if ins.op == "copy" and isinstance(ins.args[0], int):
                constants[ins.dest] = ins.args[0]

    blocks = build_cfg(folded)
    live_in = {block.name: set() for block in blocks}

    def transfer(block, kept=None):
        live = set().union(*(live_in[name] for name in block.successors))
        for ins in reversed(block.instructions):
            discardable = ins.op in {"copy", "un"} or (ins.op == "bin" and ins.args[1] != "/")
            if discardable and ins.dest not in live:
                continue
            live.difference_update(defs_of(ins))
            live.update(uses_of(ins))
            if kept is not None:
                kept.append(ins)
        return live

    changed = True
    while changed:
        changed = False
        for block in reversed(blocks):
            before = transfer(block)
            if before != live_in[block.name]:
                live_in[block.name] = before
                changed = True

    optimized = []
    for block in blocks:
        kept = []
        transfer(block, kept)
        optimized.extend(reversed(kept))
    return optimized


def lower(module, optimized=True):
    result = {}
    for function in module.functions:
        code = Lowering().function(function)
        result[function.name] = optimize(code) if optimized else code
    return result


def dump_ir(module):
    raw, optimized = lower(module, False), lower(module)
    return {name: {"before": [i.to_dict() for i in raw[name]],
                   "after": [i.to_dict() for i in optimized[name]],
                   "cfg": [asdict(b) for b in build_cfg(optimized[name])]}
            for name in raw}
