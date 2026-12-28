"""Native C100 network programs, deterministic scripts and loopback-only peers."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples/network"
RUNTIME = ROOT / "runtime"
PROGRAM = DEMO / "program.c100"
CC = os.environ.get("CC", "cc")
NO_TOOLS = dict(os.environ, PATH="", C100_CLANG="/does/not/exist")
WARNINGS = ["-Wall", "-Wextra", "-Wpedantic", "-Werror"]

# Extend the same application root to use its private import declarations.
CASES = """
void limits(Network n) {
    Endpoint local = loopback(4);
    usize i = 0;
    while (i < 32) {
        NetSocket s = net_udp(n, local);
        #check(s.error == 0);
        i = i + 1;
    }
    NetSocket exhausted = net_udp(n, local);
    #check(exhausted.error == 24 && exhausted.key == 0);
    #check(net_close(exhausted) == 9);
}

void datagrams(Network n) {
    Endpoint local = loopback(6);
    NetSocket a = net_udp(n, local);
    NetSocket b = net_udp(n, local);
    #check(a.error == 0 && b.error == 0);
    Endpoint dest = net_local(b);
    Endpoint[1] from = [local];
    u8[3] packet = [3, 2, 1];
    u8[1] buf = [42];
    #check(net_send(a, dest, view(packet, 0, 3), 1000) == 0);
    Transfer over = net_receive(b, view_mut(buf, 0, 1), 1000, view_mut(from, 0, 1));
    #check(over.error == 90 && over.count == 0 && buf[0] == 42 && from[0].port == 0);
    #check(net_send(a, dest, view(packet, 0, 0), 1000) == 0);
    Transfer bad = net_receive(b, view_mut(buf, 0, 1), 0, view_mut(from, 0, 0));
    #check(bad.error == 22);
    Transfer ok = net_receive(b, view_mut(buf, 0, 1), 1000, view_mut(from, 0, 1));
    #check(ok.error == 0 && ok.count == 0 && buf[0] == 42 && from[0].port != 0);
    #check(net_close(a) == 0 && net_close(b) == 0);
}

void dns(Network n, u32 family) {
    u8[9] host = [108, 111, 99, 97, 108, 104, 111, 115, 116];
    Endpoint[1] answers = [loopback(family)];
    Transfer denied = net_resolve(n, view(host, 0, 5), family, 443, 1, view_mut(answers, 0, 1));
    #check(denied.error == 13 && answers[0].port == 0);
    Transfer poll = net_resolve(n, view(host, 0, 9), family, 443, 0, view_mut(answers, 0, 1));
    #check(poll.error == 11);
    #check(net_cancel(n) == 0);
    Transfer stop = net_resolve(n, view(host, 0, 9), family, 443, 500, view_mut(answers, 0, 1));
    #check(stop.error == 125 && net_reset(n) == 0);
    Transfer answer = net_resolve(n, view(host, 0, 9), family, 443, 3000, view_mut(answers, 0, 1));
    #check(answer.error == 0 && answer.count == 1 && answers[0].port == 443);
    Endpoint wanted = loopback(family);
    #check(answers[0].family == family && answers[0].low == wanted.low && answers[0].high == 0);
    host[2] = 0;
    Transfer invalid = net_resolve(n, view(host, 0, 9), family, 1, 1, view_mut(answers, 0, 1));
    #check(invalid.error == 22 && invalid.count == 0 && answers[0].port == 443);
}

void pressure(Network n) {
    Endpoint local = loopback(4);
    NetSocket listener = net_listen(n, local);
    Endpoint bound = net_local(listener);
    NetSocket client = net_connect(n, bound);
    #check(client.error == 0 && net_connected(client, 2000) == 0);
    Endpoint[1] peer = [local];
    NetSocket server = net_accept(listener, 2000, view_mut(peer, 0, 1));
    #check(server.error == 0);
    u8[128] chunk = [CHUNK];
    usize i = 0;
    while (i < 131072) {
        Transfer sent = net_write(client, view(chunk, 0, 128), 0);
        if (sent.error == 11) { #check(sent.count == 0); break; }
        #check(sent.error == 0 && sent.count > 0 && sent.count <= 128);
        i = i + 1;
    }
    #check(i > 0 && i < 131072);
    #check(net_tls_client(client, view(chunk, 0, 1)) == 95);
    Transfer blocked = net_write(client, view(chunk, 0, 1), 0);
    #check(blocked.error == 9 && blocked.count == 0);
    #check(net_close(server) == 0 && net_close(listener) == 0);
}

void permissions() {
    Network forbidden = net_open(64);
    #check(forbidden.error == 13 && forbidden.id == 0);
    #check(net_destroy(forbidden) == 9);
    Network a = net_open(17);
    #check(a.error == 0);
    Network busy = net_open(1);
    #check(busy.error == 16);
    NetSocket denied = net_listen(a, loopback(4));
    #check(denied.error == 13);
    NetSocket wrong = net_udp(a, loopback(6));
    #check(wrong.error == 13);
    Endpoint any = Endpoint{family: 4, port: 0, high: 0, low: 0, error: 0};
    NetSocket wildcard = net_udp(a, any);
    #check(wildcard.error == 13);
    NetSocket first = net_udp(a, loopback(4));
    #check(first.error == 0 && net_close(first) == 0);
    NetSocket second = net_udp(a, loopback(4));
    #check(second.error == 0 && first.key != second.key && net_close(first) == 9);
    #check(net_destroy(a) == 0);
    Network b = net_open(17);
    #check(b.error == 0 && a.id != b.id);
    NetSocket next = net_udp(b, loopback(4));
    #check(next.error == 0 && next.key == first.key && net_close(first) == 9);
    #check(net_cancel(a) == 9 && net_destroy(a) == 9 && net_close(next) == 0);
    #check(net_destroy(b) == 0);
}

i32 main() {
    permissions();
    Network n = net_open(63);
    #check(n.error == 0);
    u8[10] ip = [49, 50, 55, 46, 48, 46, 48, 46, 49, 0];
    Endpoint addr = net_address(view(ip, 0, 9), 8080);
    #check(addr.error == 0 && addr.family == 4 && addr.low == 2130706433 && addr.port == 8080);
    Endpoint bad = net_address(view(ip, 0, 10), 42);
    #check(bad.error == 22 && bad.port == 0);
    dns(n, 4);
    dns(n, 6);
    datagrams(n);
    pressure(n);
    limits(n);
    return net_destroy(n);
}
""".replace("CHUNK", ", ".join(["1"] * 128))

TLS = """
void secure(Network n, u32 family, bool trusted) {
    Endpoint local = loopback(family);
    NetSocket listener = net_listen(n, local);
    Endpoint bound = net_local(listener);
    NetSocket client = net_connect(n, bound);
    #check(client.error == 0 && net_connected(client, 2000) == 0);
    Endpoint[1] peer = [local];
    NetSocket server = net_accept(listener, 2000, view_mut(peer, 0, 1));
    #check(server.error == 0);
    u8[9] name = [108, 111, 99, 97, 108, 104, 111, 115, 116];
    if (!trusted) { name[0] = 98; }
    #check(net_tls_client(client, view(name, 0, 9)) == 0);
    #check(net_tls_server(server) == 0);
    #check(net_cancel(n) == 0 && net_handshake(client, 1) == 125 && net_reset(n) == 0);
    i32 c = 11;
    i32 s = 11;
    usize i = 0;
    while (i < 500 && (c != 0 || s != 0)) {
        if (c != 0) { c = net_handshake(client, 1); }
        if (c == 13) { break; }
        #check(c == 0 || c == 11 || c == 110);
        if (s != 0) { s = net_handshake(server, 1); }
        #check(s == 0 || s == 11 || s == 110);
        i = i + 1;
    }
    if (trusted) {
        #check(c == 0 && s == 0);
        exchange(client, server);
        #check(net_tls_shutdown(client, 0) == 11);
        #check(net_tls_shutdown(server, 2000) == 0);
        #check(net_tls_shutdown(client, 2000) == 0);
    } else {
        #check(c == 13);
        Transfer blocked = net_write(client, view(name, 0, 1), 0);
        #check(blocked.error != 0 && blocked.count == 0);
    }
    #check(net_close(client) == 0 && net_close(server) == 0 && net_close(listener) == 0);
}

i32 main() {
    Network n = net_open(143);
    #check(n.error == 0);
    secure(n, 4, true);
    secure(n, 6, true);
    secure(n, 4, false);
    return net_destroy(n);
}
"""


def run(*cmd, status=0, env=None):
    result = subprocess.run(cmd, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=90)
    assert result.returncode == status, (cmd, result.returncode, result.stdout[:500],
                                         result.stderr[:1000])
    return result


def adapter(tmp, filename, policy):
    src = tmp / filename
    src.write_text(policy + '\n#include ' + json.dumps(str(RUNTIME / "network_adapter.c")) + '\n')
    return src


def tls_files(tmp):
    cert, key = tmp / "host.pem", tmp / "host.key"
    run("openssl", "req", "-new", "-x509", "-newkey", "ec",
        "-pkeyopt", "ec_paramgen_curve:P-256", "-noenc", "-days", "1",
        "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
        "-keyout", key, "-out", cert)
    settings = ("#define C100_NET_OPENSSL\n#define C100_PROGRAM_GRANTS 143u\n"
                f'#define C100_PROGRAM_CA {json.dumps(str(cert))}\n'
                f'#define C100_PROGRAM_CHAIN {json.dumps(str(cert))}\n'
                f'#define C100_PROGRAM_KEY {json.dumps(str(key))}\n')
    return adapter(tmp, "secure.c", settings)


class Stream:
    """Use the standalone compiler only for the application and its ABI.
    The separate host compiler handles the explicit trusted C adapter and CRT.
    """
    def __init__(self, path, header):
        self.path = path.resolve()
        self.header = header

    def compile(self, mode, bundle):
        result = subprocess.run([self.path, mode], input=bundle, cwd=ROOT, env=NO_TOOLS,
                                capture_output=True, timeout=60)
        assert result.returncode == 0 and not result.stderr, (mode, result.stderr[:500])
        return result.stdout

    def build(self, source, out, opt, host, obj):
        base = out.parent
        bundle = source.read_bytes() + b"\0" + (DEMO/"frames.c100").read_bytes()
        header = self.compile("--c-header", bundle)
        assert header == self.header.read_bytes(), source
        declarations = base/"direct.h"
        declarations.write_bytes(header)
        module, application, adapter = base/"app.ll", base/"app.o", base/"host.o"
        module.write_bytes(self.compile("--c-imports", bundle))
        llc = os.getenv("C100_LLC", "llc")
        if opt == "2" and os.getenv("C100_OPT"):
            optimized = base/"opt.ll"
            run(os.environ["C100_OPT"], "-passes=default<O2>", "-S", "-o", optimized, module)
            module = optimized
        run(llc, "-filetype=obj", "-O="+opt, "-o", application, module)
        run(CC, "-std=c11", *WARNINGS, "-O"+opt, "-include", declarations,
            "-c", host, "-o", adapter)
        run(CC, "-no-pie", application, adapter, *([obj] if obj else []), "-o", out)


def build(cc, source, out, opt, host=None, obj=None):
    if isinstance(cc, Stream):
        return cc.build(source, out, opt, host, obj)
    flags = []
    if host:
        flags += ["--c-imports", host]
    if obj:
        flags += ["--c-object", obj]
    run(cc, "build", source, "--opt", opt, *flags, "-o", out)


def check_drivers(tmp, drivers):
    header = tmp / "network.h"
    declarations = run(drivers[0], "c-header", PROGRAM, env=NO_TOOLS).stdout
    header.write_text(declarations)
    for cc in drivers:
        run(cc, "check", PROGRAM, env=NO_TOOLS)
        assert run(cc, "c-header", PROGRAM, env=NO_TOOLS).stdout == declarations
        run(cc, "build", PROGRAM, "-o", tmp / "denied", status=1, env=NO_TOOLS)
        assert not (tmp / "denied").exists()
    for op in (["run", PROGRAM], ["fuzz", PROGRAM, "main", "--runs", "2"],
               ["eval", PROGRAM, "main"]):
        assert "E0600" in run(drivers[0], *op, status=1, env=NO_TOOLS).stderr
    run(drivers[0], "run", DEMO / "scripted.c100", env=NO_TOOLS)
    return header


def exercise(tmp, drivers, tls, stream=None):
    header = check_drivers(tmp, drivers)
    resolver, obj, exe = tmp / "resolver", tmp / "network.o", tmp / "run"
    run(CC, "-std=c99", *WARNINGS, "-O2", RUNTIME / "network_resolver.c", "-o", resolver)
    dns = adapter(tmp, "dns.c", "#define C100_PROGRAM_GRANTS 63u\n"
                  f"#define C100_PROGRAM_RESOLVER {json.dumps(str(resolver))}")
    hosts = [DEMO / "script.c", DEMO / "loopback.c", RUNTIME / "network_adapter.c", dns]
    if tls:
        secure = tls_files(tmp)
        hosts.append(secure)
    for host in hosts:
        run(CC, "-std=c11", *WARNINGS, "-include", header, "-fsyntax-only", host)
    shutil.copy(DEMO / "frames.c100", tmp)
    app = PROGRAM.read_text().replace("i32 main()", "i32 demo()")
    tests, crypto = tmp / "cases.c100", tmp / "secure.c100"
    tests.write_text(app + CASES)
    crypto.write_text(app + TLS)
    for opt in ("0", "2"):
        run(CC, "-std=c99", *WARNINGS, "-O" + opt, "-c", RUNTIME / "network.c", "-o", obj)
        if tls:
            library = tmp / "tls.so"
            run(CC, "-std=c99", *WARNINGS, "-O" + opt, "-DC100_NET_OPENSSL",
                "-shared", "-fPIC", "-Wl,-z,defs", RUNTIME / "network.c",
                "-lssl", "-lcrypto", "-o", library)
        for cc in ([Stream(stream, header)] if stream else drivers):
            if not stream:
                build(cc, DEMO / "scripted.c100", exe, opt)
                run(exe, env=NO_TOOLS)
            build(cc, PROGRAM, exe, opt, DEMO / "script.c")
            assert "socket" not in run("nm", "-u", exe).stdout
            for _ in range(2):
                run(exe, env=NO_TOOLS)
            build(cc, PROGRAM, exe, opt, RUNTIME / "network_adapter.c", obj)
            run(exe, status=13, env=NO_TOOLS)
            build(cc, PROGRAM, exe, opt, DEMO / "loopback.c", obj)
            run(exe, env=NO_TOOLS)
            build(cc, tests, exe, opt, dns, obj)
            run(exe, env=NO_TOOLS)
            if tls:
                build(cc, crypto, exe, opt, secure, library)
                run(exe, env=NO_TOOLS)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--stream", type=Path, help="check the direct import path against the reference header")
    parser.add_argument("--tls", action="store_true", help="include offline OpenSSL 3 tests")
    parser.add_argument("drivers", nargs="*", type=Path, default=[ROOT / "build/c100"])
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="C100 network $ ", dir=ROOT / "build") as directory:
        exercise(Path(directory), [p.resolve() for p in args.drivers], args.tls, args.stream)
    print(f"Network programs passed on {'the direct stream' if args.stream else str(len(args.drivers))+' compiler(s)'} at -O0/-O2"
          + (" including TLS" if args.tls else ""))
