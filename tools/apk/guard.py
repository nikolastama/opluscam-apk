"""Calls into Android that an ordinary app may not make, or that another ROM may not have.

A camera that is part of the ROM can be sure of both, so it doesn't catch the errors. Every such call
that nothing in its method catches gets a handler of its own: the call then returns 0, false, null or
an empty text or list, and Safe.refused() writes a line to the log.
"""

import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import code_patches as C

REFUSED, MISSING = 'Ljava/lang/SecurityException;', 'Ljava/lang/LinkageError;'
CATCHES = {
    REFUSED: {f'Ljava/lang/{x};' for x in ('SecurityException', 'RuntimeException', 'Exception', 'Throwable')},
    MISSING: {f'Ljava/lang/{x};' for x in ('LinkageError', 'Error', 'Throwable')},
}
# a method, or its whole class, isn't there: only both together stand for MISSING
PARTLY = {f'Ljava/lang/{x};' for x in ('NoSuchMethodError', 'NoClassDefFoundError')}
# present everywhere, or the plumbing of calls that are guarded themselves
NOT_ANDROID = ('java/', 'sun/misc/', C.PORT, 'android/os/HwParcel', 'android/os/HwBlob', 'android/os/HidlSupport')
METHOD = re.compile(r'\n\.method [\s\S]*?\n\.end method')
INVOKE = re.compile(
    r'\n    invoke-(?:virtual|static|interface)(?:/range)? \{[^}]*\}, (L[^;\n]+;)->([\w$<>]+)(\([^\n]*)'
    r'(?:((?:\n(?: +\.line \d+)?)*)\n(    move-result(?:-wide|-object)? (\w+)))?'
)
# a guarded call parted from its result: Android would refuse the class
CUT = re.compile(r':port_after_\d+\n(?:\s*(?::try_end\w+|\.catch[^\n]*|\.line \d+)?\n)*    move-result')
TRY = re.compile(r'\n    \.catch (L[^;]+;) \{(:\w+) \.\. (:\w+)\}')


# framework methods promise these, so callers don't check for null
EMPTY = {
    'Ljava/util/ArrayList;': 'ArrayList',
    'Ljava/util/List;': 'ArrayList',
    'Ljava/util/Collection;': 'ArrayList',
    'Ljava/util/Map;': 'HashMap',
    'Ljava/util/HashMap;': 'HashMap',
    'Ljava/util/Set;': 'HashSet',
}


def nothing(kind, reg):
    """smali that puts the empty value of the type `kind` into a register"""
    if kind in 'JD':
        return f'    const-wide/16 {reg}, 0x0'
    if kind == 'Ljava/lang/String;':
        return f'    const-string {reg}, ""'
    if kind in EMPTY:
        c = f'Ljava/util/{EMPTY[kind]};'
        return f'    new-instance {reg}, {c}\n\n    invoke-direct/range {{{reg} .. {reg}}}, {c}-><init>()V'
    return f'    const/16 {reg}, 0x0'


class Api:
    """what the Android SDK says about the framework"""

    def __init__(self, platform):
        self.classes = {}
        for c in ET.parse(platform / 'data/api-versions.xml').getroot().iter('class'):
            up = [x.get('name') for x in c if x.tag in ('extends', 'implements')]
            self.classes[c.get('name')] = up, {x.get('name') for x in c if x.tag == 'method'}
        self.permission = set()
        item = re.compile(r'<item name="([\w.]+) (?:[^"(]* )?(\w+)\([^"]*">((?:(?!</item>)[\s\S])*)')
        with zipfile.ZipFile(platform / 'data/annotations.zip') as z:
            for n in z.namelist():
                for cls, method, notes in item.findall(z.read(n).decode()):
                    if 'RequiresPermission"' in notes:
                        self.permission.add((cls, method))

    def public(self, cls, method):
        """is it in the SDK, in the class itself or in one that it extends"""
        todo, seen = [cls], set()
        while todo:
            c = todo.pop()
            if c in seen or c not in self.classes:
                continue
            seen.add(c)
            up, methods = self.classes[c]
            if method in methods:
                return True
            todo += up
        return False

    def errors(self, cls, name, args):
        """the errors to expect from a call of a framework method"""
        if not self.public(cls, name + args):
            return (REFUSED, MISSING)
        return (REFUSED,) if (cls.replace('/', '.').replace('$', '.'), name) in self.permission else ()


def widen(root):
    """Where the camera has an answer for a method that is missing, it gets it for a missing class too, and the
    other way round: ColorOS always has the class, other ROMs have neither. To run before guard()."""

    def method(m):
        t = m[0]
        spans = [(c, t.index(f'\n    {a}\n'), t.index(f'\n    {b}\n'), a, b) for c, a, b in TRY.findall(t)]
        n = 0
        for c, start, end, a, b in spans:
            others = [x for x in spans if x[1] < end and start < x[2] and x[0] in PARTLY | {MISSING}]
            if c in PARTLY and len(others) == 1:
                t = t.replace(f'\n    .catch {c} {{{a} .. {b}}} ', f'\n    .catch {MISSING} {{{a} .. {b}}} ')
                n += 1
        return t, n

    def edit(t, p):
        total = 0

        def sub(m):
            nonlocal total
            new, n = method(m)
            total += n
            return new

        return METHOD.sub(sub, t), total

    return f'{C.need(sum(C.edit_smali(root, c.encode(), edit) for c in sorted(PARTLY)), "answers for missing methods")} answers'


def guard(root, api, ours):
    """`ours`: names of the classes that aren't part of Android"""
    known = {}

    def method(t):
        n = 0
        tail, spans = [], None

        def one(m):
            nonlocal n, spans
            cls = m[1][1:-1]
            if cls in ours or cls.startswith(NOT_ANDROID):
                return m[0]
            key = cls, m[2], m[3]
            if key not in known:
                known[key] = api.errors(*key)
            if not known[key]:
                return m[0]
            if spans is None:
                spans = [(c, t.index(f'\n    {a}\n'), t.index(f'\n    {b}\n')) for c, a, b in TRY.findall(t)]
            at = m.start()
            caught = {c for c, a, b in spans if a <= at < b}
            todo = [e for e in known[key] if not caught & CATCHES[e] and not (e == MISSING and PARTLY <= caught)]
            if not todo:
                return m[0]
            n += 1
            s, e, h, c = (f':port_{x}_{n}' for x in ('start', 'end', 'handler', 'after'))
            call = m[0][: m.end(3) - m.start()]
            out = f'\n    {s}{call}\n    {e}\n'
            out += ''.join(f'    .catch {x} {{{s} .. {e}}} {h}\n' for x in todo)
            zero = ''
            if m[5]:
                out += f'\n{m[5]}\n'
                kind = m[3].rpartition(')')[2]
                zero = f'\n{nothing(kind, m[6])}\n'
            tail.append(
                f'\n    {h}\n    invoke-static {{}}, L{C.PORT}/Safe;->refused()V\n{zero}\n    goto/32 {c}\n'
            )
            return f'{out}\n    {c}'

        new = INVOKE.sub(one, t)
        if n:
            if CUT.search(new):
                raise ValueError(f"a call's result is taken in another place: {new.splitlines()[1]}")
            new = new[: -len('\n.end method')] + '\n' + ''.join(tail) + '.end method'
        return new, n

    def edit(t, p):
        total = 0

        def sub(m):
            nonlocal total
            new, n = method(m[0])
            total += n
            return new

        return METHOD.sub(sub, t), total

    return f'{C.need(C.edit_smali(root, b"invoke-", edit), "framework calls")} calls'


def class_names(*roots):
    return {n[: -len('.smali')] for r in roots for n in C.classes(Path(r))}
