"""Differential JSON Pointer lookup with exact source byte ranges."""
import itertools
import json
from pathlib import Path
import random
import re
import struct
import tempfile

from test_json import CC, LIB, ROOT, prove, run
from test_json_members import BASE, KINDS, PROBE, freestanding, kind

EXAMPLE = ROOT / "examples/json_pointer.c100"
ERRORS = ("InvalidPointer", "InvalidArrayIndex", "PointerNotFound", "AmbiguousMember",
          "NotContainer", "UnexpectedEnd", "UnexpectedToken", "DepthLimit",
          "InvalidUtf8", "InvalidEscape", "InvalidSurrogate", "InvalidNumber", "UnexpectedByte")
DECODER = json.JSONDecoder()


def skip(text, i):
    while i < len(text) and text[i].isspace():
        i += 1
    return i


def children(text, opening):
    # Ask the Python JSON decoder where each child ends. Visit object names
    # individually because converting directly to dict hides duplicate keys.
    obj = text[opening] == "{"
    i = skip(text, opening + 1)
    index = 0
    while text[i] not in "]}":
        name = index
        if obj:
            name, i = DECODER.raw_decode(text, i)
            i = skip(text, i)
            assert text[i] == ":"
            i = skip(text, i + 1)
        _, end = DECODER.raw_decode(text, i)
        yield name, i
        index += 1
        i = skip(text, end)
        if text[i] == ",":
            i = skip(text, i + 1)


def resolve(doc, path):
    # Document syntax error cases are supplied separately.
    text = doc.decode()
    json.loads(text)
    try:
        pointer = path.decode()
    except UnicodeDecodeError:
        return "InvalidPointer", "End", 0, 0
    if pointer and (not pointer.startswith("/") or re.search("~(?![01])", pointer)):
        return "InvalidPointer", "End", 0, 0
    i = skip(text, 0)
    for token in pointer.split("/")[1:]:
        key = token.replace("~1", "/").replace("~0", "~")
        if text[i] == "[":
            if key == "-":
                return "PointerNotFound", "End", 0, 0
            if not re.fullmatch("0|[1-9][0-9]*", key):
                return "InvalidArrayIndex", "End", 0, 0
            if len(key) > 20:
                return "PointerNotFound", "End", 0, 0
            key = int(key)
        elif text[i] != "{":
            return "NotContainer", "End", 0, 0
        hits = [at for name, at in children(text, i) if name == key]
        if not hits:
            return "PointerNotFound", "End", 0, 0
        if len(hits) != 1:
            return "AmbiguousMember", "End", 0, 0
        i, = hits
    value, end = DECODER.raw_decode(text, i)
    return None, kind(value), len(text[:i].encode()), len(text[:end].encode())


def packet(doc, path, invalid=None):
    if isinstance(path, str):
        path = path.encode()
    error, tag, start, end = (invalid, "End", 0, 0) if invalid else resolve(doc, path)
    return struct.pack("<BBHHH", ERRORS.index(error)+1 if error else 0,
                       KINDS.index(tag), start, end, len(doc)) + doc + path


def edges():
    # RFC 6901 section 5. Pointers here are already decoded strings.
    sample = br'''  {
        "foo":["bar","baz"], "":0, "a/b":1, "c%d":2, "e^f":3,
        "g|h":4, "i\\j":5, "k\"l":6, " ":7, "m~n":8
    }  '''
    for path in ("", "/foo", "/foo/0", "/foo/1", "/", "/a~1b", "/c%d", "/e^f",
                 "/g|h", "/i\\j", '/k"l', "/ ", "/m~0n", "/foo/2", "/bar", "/foo/0/0"):
        yield packet(sample, path)
    for path in ("/", "/-", "/+1", "/00", "/01", "/-1", "/ 0", "/0 ", "/٠", "/~1",
                 "/1", "/2", "/18446744073709551615", "/18446744073709551616",
                 "/18446744073709551617", "/"+"9"*40+"a"):
        yield packet(b" [ null, true ]\n", path)
    for path in ("/~01", "/~1", "/~0", "/~10", "/01", "/-", "//", "/a%2Fb", "/a~1b"):
        yield packet(br'{"~1":1,"/":2,"~":3,"/0":4,"01":5,"-":6,"":{"":7},"a%2Fb":8}', path)
    for path in ("/a", "/b", "/c", "", "/a/0"):
        yield packet(br'{"a":0,"\u0061":1,"b":false}', path)
    for path in ("/\0", "/\t\n", "/é", "/e\u0301", "/😀", "/😀/0", "/🐋", "/€"):
        yield packet(br'{"\u0000":0,"\t\n":1,"\u00e9":2,"\ud83d\ude00":[1],"\u20ac":4}', path)
    for path in ("foo", "#", "#/foo", "~", "/~", "/~2", "/~/", "/missing/~bad",
                 b"/\xff", b"/\xc0\x80", b"/\xed\xa0\x80", b"/missing/\xe2\x82"):
        yield packet(b"{}", path)
    for doc, path in [(b"false", ""), (b" 42 ", ""), (b'"hello" ', ""), (b"null", "/"),
                      (b"{}", "/"), (b"[]", "/0"), (b'{"a":[{},{"": [1, 2]}]}', "/a/1//1"),
                      (br'{"\/":0,"/":1}', "/~1"), ('{"😀":2,"\\ud83d\\ude00":3}'.encode(), "/😀")]:
        yield packet(doc, path)
    # A later syntax error takes precedence over lookup and pointer syntax.
    for doc, error in [(b"", "UnexpectedEnd"), (b'{"a":1', "UnexpectedEnd"),
                       (b'{"a":1,}', "UnexpectedToken"), (b'{"a":1}{}', "UnexpectedToken"),
                       (b'{"a":1,"x":01}', "InvalidNumber"), (b'{"a":1,"x":"\xff"}', "InvalidUtf8"),
                       (br'{"a":1,"x":"\ud800"}', "InvalidSurrogate"),
                       (br'{"a":1,"x":"\q"}', "InvalidEscape"),
                       (b"["*65+b"0"+b"]"*65, "DepthLimit")]:
        yield packet(doc, "/a", error)
        yield packet(doc, "#", error)


def escape(name):
    return str(name).replace("~", "~0").replace("/", "~1")


def corpus():
    yield from edges()
    # Whitespace may precede every delimiter. Root and child spans exclude
    # surrounding padding, and later invalid bytes keep their lexical error.
    for path in ("", "/a", "/a/0", "/a/1"):
        yield packet(b' \n\r\t{ "a" \r: \t[ \n{ } , true ] \n}\r ', path)
    yield packet(b" \t\r\n ", "", "UnexpectedEnd")
    yield packet(b"[\t0\x0b,1]", "", "InvalidNumber")
    yield packet(b"[\t{}\x0b,1]", "", "UnexpectedByte")
    yield packet(b"[0] \n\t\x0c", "", "UnexpectedByte")
    yield packet(b"[0] \n\t{", "", "UnexpectedToken")
    for size in range(6):
        for chars in itertools.product("~01/a", repeat=size):
            key = "".join(chars)
            doc = json.dumps({key: 1, "~1": 2, "/": 3}).encode()
            yield packet(doc, "/" + key)
            yield packet(doc, "/" + escape(key))
    rng = random.Random(6901)
    names = ["", "01", "~", "a/b", "~10/~0", "é", "e\u0301", "€", "😀", "\0", "\t\\", '"']
    values = [None, True, False, 12, -1.25e-22, "abc", "🐋", {}, [1, False], {"n": 5}]
    for _ in range(350):
        item = rng.choice(values)
        parts = []
        for _ in range(rng.randrange(1, 8)):
            if rng.getrandbits(1):
                name = rng.choice(names)
                item = {"first": rng.choice(values), name: item, "last": 0}
                parts.append(escape(name))
            else:
                index = rng.randrange(4)
                item = rng.choices(values, k=index) + [item, {"extra": "€"}]
                parts.append(str(index))
        doc = json.dumps(item, indent=rng.choice((None, 1)), ensure_ascii=rng.choice([True, False])).encode()
        path = "/" + "/".join(reversed(parts))
        yield packet(doc, path)
        yield packet(doc, path + "/missing")
    deep = b"["*64+b"0"+b"]"*64
    yield packet(deep, "/0"*64)
    yield packet(deep, "/0"*65)
    yield packet(b"[1]", "/" + "9"*4096)
    yield packet(b"[1]", "/" + "9"*4096 + "x")
    long_name = "😃a/~"*512
    yield packet(json.dumps({long_name: 1}).encode(), "/" + escape(long_name))
    yield packet(json.dumps(list(range(1024))).encode(), "/1023")


CHECK = BASE + """
#pure #terminates
u8 failure(json.JsonError e) {
""" + "".join(f"if (e == json.JsonError.{name}) {{ return {i}; }}\n"
             for i, name in enumerate(ERRORS, 1)) + """
    return 255;
}

#pure #terminates
u8 tag(json.Kind k) {
""" + "".join(f"if (k == json.Kind.{name}) {{ return {i}; }}\n"
             for i, name in enumerate(KINDS)) + """
    return 255;
}

#pure #terminates
bool check_case(slice<u8> packet) {
    if (packet.len < 8) { return false; }
    usize n = word(packet[6], packet[7]);
    if (n > packet.len - 8) { return false; }
    usize end = 8 + n;
    auto doc = view(packet, 8, end);
    auto path = view(packet, end, packet.len);
    match (json.pointer(doc, path)) {
        Err(e) => { return failure(e) == packet[0]; }
        Ok(value) => {
            return packet[0] == 0 && tag(value.kind) == packet[1]
                && value.start == word(packet[2], packet[3]) && value.end == word(packet[4], packet[5]);
        }
    }
}
"""


def hosted(rows):
    data = b"".join(struct.pack("<H", len(row)) + row for row in rows)
    return """
#pure #terminates
bool check_all(slice<u8> data) {
    usize i = 0;
    while (i < data.len)
        #invariant(i <= data.len)
        #decreases(data.len - i)
    {
        if (data.len - i < 2) { return false; }
        usize n = word(data[i], data[i + 1]);
        usize start = i + 2;
        if (n > data.len - start) { return false; }
        usize end = start + n;
        if (!check_case(view(data, start, end))) { return false; }
        i = end;
    }
    return true;
}

#pure #terminates i32 main() {
""" + f"u8[{len(data)}] data = {list(data)};" + """
    if (check_all(view(data, 0, data.len))) { return 0; }
    return 1;
}
"""


def main():
    prove(LIB)
    item, = (x for x in json.loads(run(CC, "index", LIB))["api"] if x["id"] == "std.json.pointer")
    assert item["public"] and item["allocation"] == "none" and item["verification"] == "verified"
    assert item["modes"] == ["shared", "shared"] and item["capabilities"] == ["core"] and not item["effects"]
    assert item["successType"] == "std.json.Token" and item["errorType"] == "std.json.JsonError"
    assert {"std.json.JsonError." + name for name in ERRORS} <= set(item["errors"])
    with tempfile.TemporaryDirectory(prefix="json pointer ") as folder:
        tmp = Path(folder)
        probe = tmp / "pointer_core.c100"
        probe.write_text("module probe;\n" + CHECK + PROBE)
        prove(probe)
        count = freestanding(tmp, probe, corpus)
        print(f"JSON Pointer passed {count} freestanding cases per optimization level")
        source = tmp / "hosted.c100"
        source.write_text("module hosted;\n" + CHECK + hosted(edges()))
        binary = tmp / "run"
        for unit in (EXAMPLE, source):
            prove(unit)
            run(CC, "run", unit)
            for level in ("0", "2"):
                run(CC, "build", unit, "--opt", level, "-o", binary)
                run(binary)
    print("RFC 6901 examples, decoded key matching, array indices and typed errors passed")


if __name__ == "__main__":
    main()
