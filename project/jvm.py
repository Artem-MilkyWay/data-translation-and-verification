"""Emit JVM class files directly from TAC. All values occupy one JVM slot."""

from struct import pack

from ir import var_name
from .tac import int32

ARRAY = "LImmutableIntArray;"
TUPLE = "[I"
RUNTIME = "ImmutableIntArray"
JVM_TYPE = {"int": "I", "int[]": ARRAY}


class EmitError(ValueError):
    pass


def u2(value):
    return pack(">H", value)


def u4(value):
    return pack(">I", value)


class ConstantPool:
    def __init__(self):
        self.entries = []
        self.indices = {}

    def add(self, tag, data):
        key = (tag, data)
        if key not in self.indices:
            if len(self.entries) >= 65534:
                raise EmitError("JVM constant pool limit exceeded")
            self.entries.append(bytes([tag]) + data)
            self.indices[key] = len(self.entries)
        return self.indices[key]

    def utf(self, name):
        # JVM names emitted by the compiler and descriptors are ASCII.
        encoded = name.encode("ascii")
        if len(encoded) > 65535:
            raise EmitError("JVM name limit exceeded")
        return self.add(1, u2(len(encoded)) + encoded)

    def cls(self, name):
        return self.add(7, u2(self.utf(name)))

    def integer(self, number):
        return self.add(3, pack(">i", int32(number)))

    def member(self, tag, owner, name, desc):
        signature = self.add(12, u2(self.utf(name)) + u2(self.utf(desc)))
        return self.add(tag, u2(self.cls(owner)) + u2(signature))


class ClassFile:
    def __init__(self, name):
        self.name = name
        self.pool = ConstantPool()
        self.methods = []

    def method(self, name, desc, code, locals_count, stack):
        data = code.finish()
        if len(data) > 65535 or locals_count > 65535:
            raise EmitError(f"JVM method size or local-slot limit exceeded in '{name}'")
        code_attr = u2(stack) + u2(locals_count) + u4(len(data)) + data + u2(0) + u2(0)
        self.methods.append(
            u2(0x0009) + u2(self.pool.utf(name)) + u2(self.pool.utf(desc)) + u2(1)
            + u2(self.pool.utf("Code")) + u4(len(code_attr)) + code_attr
        )

    def to_bytes(self):
        this = self.pool.cls(self.name)
        parent = self.pool.cls("java/lang/Object")
        # Version 49 uses JVM type inference for verification, without StackMapTable.
        return (b"\xca\xfe\xba\xbe" + u2(0) + u2(49)
                + u2(len(self.pool.entries) + 1) + b"".join(self.pool.entries)
                + u2(0x0031) + u2(this) + u2(parent) + u2(0) + u2(0)
                + u2(len(self.methods)) + b"".join(self.methods) + u2(0))


class Code:
    def __init__(self, pool):
        self.pool = pool
        self.data = bytearray()
        self.labels = {}
        self.fixups = []

    def op(self, *values):
        self.data.extend(values)

    def indexed(self, opcode, index):
        self.op(opcode)
        self.data.extend(u2(index))

    def push(self, number):
        number = int32(number)
        if -1 <= number <= 5:
            self.op(0x03 + number)
        elif -128 <= number <= 127:
            self.op(0x10, number & 255)
        elif -32768 <= number <= 32767:
            self.indexed(0x11, number & 65535)
        else:
            self.indexed(0x13, self.pool.integer(number))

    def local(self, opcode, slot):
        if slot <= 255:
            self.op(opcode, slot)
        elif slot <= 65535:
            self.op(0xc4)
            self.indexed(opcode, slot)
        else:
            raise EmitError("JVM local-slot limit exceeded")

    def label(self, name):
        self.labels[name] = len(self.data)

    def jump(self, name):
        self.fixups.append((len(self.data), name))
        self.op(0xc8, 0, 0, 0, 0)  # goto_w

    def invoke(self, opcode, owner, name, desc):
        self.indexed(opcode, self.pool.member(10, owner, name, desc))

    def new_int_array(self, length):
        self.push(length)
        self.op(0xbc, 10)

    def finish(self):
        for origin, name in self.fixups:
            self.data[origin + 1:origin + 5] = pack(">i", self.labels[name] - origin)
        return bytes(self.data)


def descriptor(function):
    params = "".join(JVM_TYPE[p.inferred_type.kind] for p in function.params)
    result = TUPLE if len(function.returns) > 1 else JVM_TYPE[function.returns[0].inferred_type.kind]
    return f"({params}){result}"


ARITHMETIC = {"+": 0x60, "-": 0x64, "*": 0x68, "/": 0x6c}
INVERSE_COMPARE = {"==": 0xa0, "!=": 0x9f, "<": 0xa2, ">=": 0xa1,
                   ">": 0xa4, "<=": 0xa3}


class MethodEmitter:
    def __init__(self, owner, signatures, function):
        self.owner = owner
        self.signatures = signatures
        self.function = function
        self.code = Code(owner.pool)
        self.slots = {}
        for var in function.params + function.returns + function.uses:
            self.allocate(var_name(var), JVM_TYPE[var.inferred_type.kind])

    def allocate(self, name, typ):
        if name not in self.slots:
            self.slots[name] = (len(self.slots), typ)
        return self.slots[name]

    def load(self, operand):
        if isinstance(operand, int):
            self.code.push(operand)
            return
        slot, typ = self.slots[operand]
        self.code.local(0x15 if typ == "I" else 0x19, slot)

    def store(self, dest, typ):
        slot, declared = self.allocate(dest, typ)
        if typ != declared:
            raise EmitError(f"Inconsistent type for TAC value {dest}")
        self.code.local(0x36 if typ == "I" else 0x3a, slot)

    def call(self, name, args):
        for arg in args:
            self.load(arg)
        if name == "@empty":
            self.code.new_int_array(0)
            self.code.invoke(0xb8, RUNTIME, "of", "([I)" + ARRAY)
            return ARRAY
        if name == "@with":
            self.code.invoke(0xb6, RUNTIME, "with", "(II)" + ARRAY)
            return ARRAY
        if name == "length":
            self.code.invoke(0xb6, RUNTIME, "length", "()I")
            return "I"
        desc = self.signatures[name]
        self.code.invoke(0xb8, self.owner.name, name, desc)
        return desc.split(")", 1)[1]

    def instruction(self, ins):
        code, args = self.code, ins.args
        if ins.op == "label":
            code.label(args[0])
        elif ins.op == "jump":
            code.jump(args[0])
        elif ins.op == "branch":
            value, yes, no = args
            self.load(value)
            code.op(0x99, 0, 8)  # ifeq skips the five-byte goto_w
            code.jump(yes)
            code.jump(no)
        elif ins.op == "copy":
            self.load(args[0])
            typ = "I" if isinstance(args[0], int) else self.slots[args[0]][1]
            self.store(ins.dest, typ)
        elif ins.op == "un":
            op, value = args
            self.load(value)
            if op == "not":
                code.op(0x04, 0x82)  # iconst_1, ixor (normalized booleans)
            else:
                code.op(0x74)
            self.store(ins.dest, "I")
        elif ins.op == "bin":
            left, op, right = args
            self.load(left)
            self.load(right)
            if op in ARITHMETIC:
                code.op(ARITHMETIC[op])
            else:
                # Branch over iconst_1 / goto to iconst_0 when the comparison is false.
                code.op(INVERSE_COMPARE[op], 0, 7, 0x04, 0xa7, 0, 4, 0x03)
            self.store(ins.dest, "I")
        elif ins.op == "load":
            self.load(args[0])
            self.load(args[1])
            code.invoke(0xb6, RUNTIME, "get", "(I)I")
            self.store(ins.dest, "I")
        elif ins.op == "call":
            self.store(ins.dest, self.call(*args))
        elif ins.op == "call_multi":
            name, arguments, targets = args
            self.call(name, arguments)
            for index, dest in enumerate(targets):
                code.op(0x59)  # dup tuple reference
                code.push(index)
                code.op(0x2e)  # iaload
                self.store(dest, "I")
            code.op(0x57)  # pop original tuple reference
        elif ins.op == "return":
            if len(args) == 1:
                self.load(args[0])
                code.op(0xac if self.slots[args[0]][1] == "I" else 0xb0)
            else:
                code.new_int_array(len(args))
                for index, value in enumerate(args):
                    code.op(0x59)
                    code.push(index)
                    self.load(value)
                    code.op(0x4f)  # iastore
                code.op(0xb0)
        else:
            raise EmitError(f"Unsupported TAC instruction: {ins.op}")

    def emit(self, instructions):
        # The source leaves unassigned scalar values undefined. Zero keeps their JVM slots typed.
        for var in self.function.returns + self.function.uses:
            if var.inferred_type.kind == "int":
                self.code.push(0)
                self.store(var_name(var), "I")
        for ins in instructions:
            self.instruction(ins)
        max_arguments = max((len(i.args[1]) for i in instructions
                             if i.op in {"call", "call_multi"}), default=0)
        self.owner.method(self.function.name, self.signatures[self.function.name],
                          self.code, len(self.slots), max(4, max_arguments))


def emit_module(name, module, ir):
    owner = ClassFile(name)
    signatures = {function.name: descriptor(function) for function in module.functions}
    if len(signatures) > 65535:
        raise EmitError("JVM method count limit exceeded")
    for function in module.functions:
        MethodEmitter(owner, signatures, function).emit(ir[function.name])
    return owner.to_bytes()


def emit_launcher(name, module_name, function, arguments):
    """A temporary JVM entry point that calls a Funny method and prints its value."""
    owner = ClassFile(name)
    code = Code(owner.pool)
    for value in arguments:
        if isinstance(value, list):
            code.new_int_array(len(value))
            for index, element in enumerate(value):
                code.op(0x59)
                code.push(index)
                code.push(element)
                code.op(0x4f)
            code.invoke(0xb8, RUNTIME, "of", "([I)" + ARRAY)
        else:
            code.push(value)
    desc = descriptor(function)
    code.invoke(0xb8, module_name, function.name, desc)
    result = desc.split(")", 1)[1]
    if result == ARRAY:
        # Convert the returned immutable value to a JVM int[] for Arrays.toString.
        code.local(0x3a, 1)
        code.local(0x19, 1)
        code.invoke(0xb6, RUNTIME, "length", "()I")
        code.op(0xbc, 10)
        code.local(0x3a, 2)
        code.push(0)
        code.local(0x36, 3)
        code.label("head")
        code.local(0x15, 3)
        code.local(0x19, 2)
        code.op(0xbe)  # arraylength
        code.op(0xa1, 0, 8)  # if_icmplt enters the body
        code.jump("end")
        code.local(0x19, 2)
        code.local(0x15, 3)
        code.local(0x19, 1)
        code.local(0x15, 3)
        code.invoke(0xb6, RUNTIME, "get", "(I)I")
        code.op(0x4f, 0x84, 3, 1)  # iastore, iinc 3 by 1
        code.jump("head")
        code.label("end")
        code.local(0x19, 2)
    if result in {ARRAY, TUPLE}:
        code.invoke(0xb8, "java/util/Arrays", "toString", "([I)Ljava/lang/String;")
        result = "Ljava/lang/String;"
    code.indexed(0xb2, code.pool.member(9, "java/lang/System", "out", "Ljava/io/PrintStream;"))
    code.op(0x5f)  # swap, so receiver precedes the argument
    code.invoke(0xb6, "java/io/PrintStream", "println", f"({result})V")
    code.op(0xb1)
    owner.method("main", "([Ljava/lang/String;)V", code, 4, len(arguments) + 4)
    return owner.to_bytes()
