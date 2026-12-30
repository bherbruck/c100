"""Direct TLS with temporary trust roots and only controlled loopback sockets."""
import argparse
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
import tempfile

from test_seed_platform import malformed_clock, project, verify_binds
from test_seed_stream import ROOT, command, compile_module, tool_env

MODE = "--linux-loopback-tls"
NETWORK = ROOT / "examples/network"
APP = (NETWORK / "secure.c100").read_bytes()
LAUNCH = ("--tls", "root.pem", "local.pem", "leaf.key")

# The server withholds its handshake. Exercise a real stalled client,
# cancellation, refusal of application bytes and irreversible failure.
STALLED = b"""
    auto control=net.TlsControl{clock:linux_clock,wait:linux_wait,step:linux_handshake};
    auto budget=net.deadline_with(linux_clock,2000,0);
    i64 rc=linux_handshake(client);
    while (rc==-115) {
        #check(net.ready_with(linux_clock,linux_wait,client,budget,1)==0);
        rc=linux_handshake(client);
    }
    #check(rc==-11 && linux_wait(client,0,0,1)==-110);
    i64 timer=linux_timer(5);
    #check(timer>0 && linux_wait(client,timer,0,2000)==-125);
    #check(net.tls_complete(control,client,net.deadline_with(linux_clock,2000,timer))==-125);
    #check(net.tls_complete(control,client,net.deadline_with(linux_clock,20,0))==-110);
    #check(linux_handshake(timer)==-9 && linux_close(timer)==0);
    #check(linux_finish(timer)==-9 && linux_close(timer)==-9);
    u8[1] data=[99];
    #check(linux_pull(client,view_mut(data,0,1))==-71 && data[0]==99);
    #check(linux_push(client,view(data,0,1))==-71 && linux_handshake(client)==-71);
    return true;
"""

# A read retry cannot switch sizes or turn into an unrelated operation.
PENDING = b"""
    auto budget=net.deadline_with(linux_clock,2000,0);
    #check(both(linux_handshake,client,server,budget));
    u8[2] data=[71,72];
    #check(linux_pull(server,view_mut(data,0,0))==-22);
    #check(linux_push(server,view(data,0,0))==-22);
    #check(linux_pull(server,view_mut(data,0,2))==-11);
    #check(linux_pull(server,view_mut(data,0,2))==-11);
    #check(linux_pull(server,view_mut(data,0,1))==-71);
    #check(data[0]==71 && data[1]==72);
    #check(linux_finish(server)==-71 && linux_push(server,view(data,0,2))==-71);
    return true;
"""

# A wait cancellation and an invalid size must leave the original
# pending read intact. Commit only the received prefix. Then consume
# the authenticated close alert and finish both shutdown operations.
PREFIX = b"""
    auto budget=net.deadline_with(linux_clock,2000,0);
    #check(both(linux_handshake,client,server,budget));
    u8[3] data=[71,72,73];
    #check(linux_pull(server,view_mut(data,0,3))==-11);
    i64 timer=linux_timer(5);
    #check(timer>0 && linux_wait(server,timer,0,2000)==-125);
    #check(linux_close(timer)==0);
    #check(linux_pull(server,view_mut(data,0,0))==-22);
    #check(linux_pull(server,view_mut(data,0,3))==-11 && data[0]==71);
    u8[1] reply=[42];
    #check(send(client,view(reply,0,1),budget));
    i64 n=linux_pull(server,view_mut(data,0,3));
    while (pending(n)) {
        #check(net.ready_with(linux_clock,linux_wait,server,budget,want_direction(n))==0);
        n=linux_pull(server,view_mut(data,0,3));
    }
    #check(n==1 && data[0]==42 && data[1]==72 && data[2]==73);
    i64 bye=linux_finish(client);
    while (bye==-115) {
        #check(net.ready_with(linux_clock,linux_wait,client,budget,1)==0);
        bye=linux_finish(client);
    }
    #check(bye==-11);
    n=linux_pull(server,view_mut(data,0,3));
    while (pending(n)) {
        #check(net.ready_with(linux_clock,linux_wait,server,budget,want_direction(n))==0);
        n=linux_pull(server,view_mut(data,0,3));
    }
    #check(n==0 && data[0]==42 && data[1]==72 && data[2]==73);
    #check(both(linux_finish,client,server,budget));
    return linux_pull(server,view_mut(data,0,3))==-71;
"""

# An unclean peer close must not turn into authenticated EOF.
TRUNCATED = b"""
    auto budget=net.deadline_with(linux_clock,2000,0);
    #check(both(linux_handshake,client,server,budget));
    #check(linux_close(server)==0);
    u8[1] data=[99];
    i64 rc=linux_pull(client,view_mut(data,0,1));
    while (pending(rc)) {
        #check(net.ready_with(linux_clock,linux_wait,client,budget,want_direction(rc))==0);
        rc=linux_pull(client,view_mut(data,0,1));
    }
    #check(rc==-71 && data[0]==99);
    return true;
"""


# Real decrypted data can already be available when the timer expires.
# A cancelled transfer must leave the caller's slice and provider state
# alone. A fresh budget can consume the entire queued record.
CANCELLED = b"""
    auto budget=net.deadline_with(linux_clock,2000,0);
    #check(both(linux_handshake,client,server,budget));
    u8[2] data=[71,72];
    u8[2] reply=[41,42];
    i64 timer=linux_timer(5);
    #check(timer>0 && linux_wait(server,timer,0,2000)==-125);
    auto stop=net.deadline_with(linux_clock,2000,timer);
    auto control=net.TlsControl{clock:linux_clock,wait:linux_wait,step:linux_finish};
    #check(net.tls_pair(control,client,server,stop)==-125);
    auto writer=net.tls_write_all(transport(),client,view(reply,0,2),1,stop);
    #check(writer.error==-125 && writer.count==0 && !writer.eof);
    #check(send(client,view(reply,0,2),budget));
    auto first=net.tls_read_exact(transport(),server,view_mut(data,0,1),budget);
    #check(first.error==0 && !first.eof && first.count==1 && data[0]==41);
    auto blocked=net.tls_read_exact(transport(),server,view_mut(data,1,2),stop);
    #check(blocked.error==-125 && blocked.count==0 && !blocked.eof && data[1]==72);
    #check(linux_close(timer)==0);
    #check(receive(server,view_mut(data,1,2),budget) && data[1]==42);
    return both(linux_finish,client,server,budget);
"""

# No sockets or provider. Return opposite readiness requirements after
# a valid prefix. A poll for the wrong direction fails the assertion.
TRANSFER_SCRIPT = b"""module script;
import std.net;
i64 now(){ return 7; }
i64 wait_for(i64 key,i64 timer,i32 direction,i32 ms){
    if (ms==0) {
        if (timer==1) { return -125; }
        return -11;
    }
    #check(ms==10);
    if (key==1) { #check(direction==1); return -110; }
    #check(key==2 && direction==0);
    return -125;
}
i64 pull(i64 key,slice_mut<u8> bytes){
    #check(bytes.len>0 && key!=7);
    if (key==3) { return 0; }
    if (key==4) { return -71; }
    if (key==5) { return 100; }
    if (key==1 && bytes.len==1) { return -115; }
    bytes[0]=42;
    return 1;
}
i64 push(i64 key,slice<u8> bytes){
    #check(bytes.len>0 && key!=7);
    if (key==3) { return 0; }
    if (key==4) { return -71; }
    if (key==5) { return 100; }
    if (key==2 && bytes[0]==72) { return -11; }
    return 1;
}
i64 step(i64 key){
    if (key==1 || key==8) { return 0; }
    if (key==2 || key==4) { return -115; }
    if (key==3 || key==5 || key==9) { return -11; }
    if (key==6) { return 1; }
    if (key==10) { return -71; }
    #check(false);
    return -71;
}
i64 poll_step(i64 key,i64 timer,i32 direction,i32 ms){
    if (timer==1) { #check(ms==0); return -125; }
    if (ms==10) {
        #check((key==2 && direction==1) || (key==3 && direction==0));
        return -110;
    }
    if (ms==1) { #check(key==4 && direction==1); return -125; }
    #check(ms==0);
    if (key==2) { #check(direction==1); return 0; }
    if (key==3) { #check(direction==0); return -9; }
    if (key==9) { #check(direction==0); return -125; }
    #check((key==4 && direction==1) || (key==5 && direction==0));
    return -11;
}
void controls(){
    auto io=net.TlsControl{clock:now,wait:poll_step,step:step};
    auto budget=net.Budget{until:17,timer:0};
    auto stop=net.Budget{until:17,timer:1};
    #check(net.tls_pair(io,1,8,budget)==0);
    #check(net.tls_pair(io,7,7,budget)==-22 && net.tls_pair(io,0,7,budget)==-22);
    #check(net.tls_pair(io,6,7,budget)==-5 && net.tls_pair(io,10,7,budget)==-71);
    #check(net.tls_pair(io,7,1,stop)==-125);
    #check(net.tls_pair(io,2,3,budget)==-9 && net.tls_pair(io,2,9,budget)==-125);
    #check(net.tls_pair(io,4,5,budget)==-125);
    #check(net.tls_pair(io,1,3,budget)==-110 && net.tls_pair(io,2,1,budget)==-110);
    #check(net.tls_complete(io,1,budget)==0 && net.tls_complete(io,6,budget)==-5);
    #check(net.tls_complete(io,2,budget)==-110 && net.tls_complete(io,3,budget)==-110);
    #check(net.tls_complete(io,7,stop)==-125 && net.tls_complete(io,0,budget)==-22);
}
i32 main(){
    controls();
    auto io=net.Tls{clock:now,wait:wait_for,pull:pull,push:push};
    auto budget=net.Budget{until:17,timer:2};
    u8[2] data=[71,72];
    auto partial=net.tls_read_exact(io,1,view_mut(data,0,2),budget);
    #check(partial.count==1 && partial.error==-110 && !partial.eof && data[0]==42 && data[1]==72);
    auto sent=net.tls_write_all(io,2,view(data,0,2),2,budget);
    #check(sent.count==1 && sent.error==-125 && !sent.eof);
    auto eof=net.tls_read_exact(io,3,view_mut(data,0,2),budget);
    #check(eof.count==0 && eof.error==0 && eof.eof);
    auto truncated=net.tls_read_exact(io,4,view_mut(data,0,2),budget);
    #check(truncated.count==0 && truncated.error==-71 && !truncated.eof);
    #check(net.tls_write_all(io,3,view(data,0,2),1,budget).error==-5);
    #check(net.tls_write_all(io,4,view(data,0,2),1,budget).error==-71);
    #check(net.tls_write_all(io,5,view(data,0,2),1,budget).error==-5);
    #check(net.tls_read_exact(io,5,view_mut(data,0,2),budget).error==-5);
    #check(net.tls_write_all(io,6,view(data,0,2),16384,budget).count==2);
    #check(net.tls_read_exact(io,6,view_mut(data,0,2),budget).count==2);
    #check(data[0]==42 && data[1]==42);
    #check(net.tls_write_all(io,7,view(data,0,2),0,budget).error==-22);
    #check(net.tls_write_all(io,7,view(data,0,2),16385,budget).error==-22);
    #check(net.tls_read_exact(io,7,view_mut(data,0,0),budget).count==0);
    auto expired=net.Budget{until:7,timer:0};
    auto stop=net.Budget{until:17,timer:1};
    #check(net.tls_read_exact(io,7,view_mut(data,0,2),expired).error==-110);
    #check(net.tls_write_all(io,7,view(data,0,2),1,stop).error==-125);
    return 0;
}
"""


def variant(body):
    start = APP.index(b"{", APP.index(b"bool exchange(")) + 1
    end = APP.index(b"\n}", start)
    source = APP[:start] + body + APP[end:]
    source += b"""
bool pending(i64 status) {
    return status==-11 || status==-115;
}

i32 want_direction(i64 status) {
    if (status==-115) { return 1; }
    return 0;
}

"""
    if body == TRUNCATED:
        # The test deliberately closed the borrowed peer. The owner's
        # cleanup must surface the stale key after a successful exchange.
        source = source.replace(b"if (status==0) { return 0; }", b"if (status==-9) { return 0; }")
    return source


def crl_bundles(folder):
    # Trust only the root. In the two-level cases the server supplies
    # the intermediate and the bundle supplies both issuers' signed CRLs.
    def issue(*args):
        subprocess.run([shutil.which("openssl"), *args], cwd=folder, check=True,
                       capture_output=True, timeout=10)

    def sign(csr, cert, ca, serial, extensions):
        (folder/"extensions").write_text(extensions)
        issue("x509", "-req", "-in", csr+".csr", "-CA", ca+".pem", "-CAkey", ca+".key",
              "-set_serial", str(serial), "-days", "1", "-extfile", "extensions", "-out", cert+".pem")

    def pem(name):
        return (folder/(name+".pem")).read_bytes()

    def bundle(label, *parts):
        (folder/(label+".pem")).write_bytes(pem("root")+b"".join(pem(n) for n in parts))

    def list_for(name, ca="root", revoked=None, dates=()):
        (folder/"index").write_text("")
        (folder/"ca.cnf").write_text(f"""[ca]
default_ca=authority
[authority]
database=index
certificate={ca}.pem
private_key={ca}.key
default_md=sha256
default_crl_days=1
""")
        if revoked:
            issue("ca", "-config", "ca.cnf", "-revoke", revoked+".pem", "-batch")
        issue("ca", "-config", "ca.cnf", "-gencrl", "-out", name+".pem", *dates)

    issue("req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
          "-subj", "/CN=Intermediate", "-keyout", "inter.key", "-out", "inter.csr")
    sign("inter", "inter", "root", 21, "basicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\n")
    sign("leaf", "child", "inter", 22, "basicConstraints=critical,CA:FALSE\nextendedKeyUsage=serverAuth\n"
                                        "subjectAltName=DNS:other.test\n")
    (folder/"chain.pem").write_bytes(pem("child")+pem("inter"))
    list_for("clean")
    list_for("old", dates=("-crl_lastupdate", "20000101000000Z", "-crl_nextupdate", "20000102000000Z"))
    list_for("future", dates=("-crl_lastupdate", "20990101000000Z", "-crl_nextupdate", "20990102000000Z"))
    issue("crl", "-in", "clean.pem", "-badsig", "-out", "bad-signature.pem")
    list_for("foreign", "other")
    list_for("leaf-revoked", revoked="wrong")
    list_for("ca-revoked", revoked="inter")
    list_for("sub", "inter")
    list_for("sub-revoked", "inter", revoked="child")
    bundle("current", "clean")
    bundle("expired", "old")
    bundle("early", "future")
    bundle("invalid-crl", "bad-signature")
    bundle("mismatch", "foreign")
    bundle("revoked", "leaf-revoked")
    bundle("chain-good", "clean", "sub")
    bundle("chain-bad", "ca-revoked", "sub")
    bundle("chain-leaf", "clean", "sub-revoked")
    bundle("chain-missing", "sub")


def credentials(folder):
    openssl = shutil.which("openssl")
    assert openssl, "OpenSSL 3 is required for disposable local test certificates"

    def issue(*args):
        subprocess.run([openssl, *args], cwd=folder, check=True, capture_output=True, timeout=10)

    for name in ("root", "other"):
        issue("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
              "-nodes", "-days", "1", "-subj", f"/CN={name}", "-addext", "basicConstraints=critical,CA:TRUE",
              "-keyout", f"{name}.key", "-out", f"{name}.pem")
    issue("req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
          "-subj", "/CN=localhost", "-keyout", "leaf.key", "-out", "leaf.csr")
    for serial, (name, dns) in enumerate((("local", "localhost"), ("wrong", "other.test"), ("cn", ""), ("wildcard", "*.site.test")), 2):
        ext = "basicConstraints=critical,CA:FALSE\nextendedKeyUsage=serverAuth\n"
        if dns:
            ext += f"subjectAltName=DNS:{dns}\n"
        (folder / "extensions").write_text(ext)
        issue("x509", "-req", "-in", "leaf.csr", "-CA", "root.pem", "-CAkey", "root.key",
              "-set_serial", str(serial), "-days", "1", "-extfile", "extensions", "-out", f"{name}.pem")
    # Independent issuer and key for mTLS. A server-only leaf signed by
    # the same CA must still fail the provider's TLS client purpose check.
    issue("req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
          "-subj", "/CN=agent.service.test", "-keyout", "client.key", "-out", "client.csr")
    # Same trusted issuer, subject and key. Only the intended DNS SAN can
    # satisfy the named client grant. Wildcards and CN fallback must fail.
    variants = [("clientAuth", "clientAuth", ""), ("serverAuth", "serverAuth", "agent.service.test"),
                ("named", "clientAuth", "agent.service.test"), ("another", "clientAuth", "other.service.test"),
                ("pattern", "clientAuth", "*.service.test")]
    for serial, (label, usage, dns) in enumerate(variants, 6):
        san = f"subjectAltName=DNS:{dns}\n" if dns else ""
        (folder/"extensions").write_text(f"basicConstraints=critical,CA:FALSE\nextendedKeyUsage={usage}\n"+san)
        issue("x509", "-req", "-in", "client.csr", "-CA", "other.pem", "-CAkey", "other.key",
              "-set_serial", str(serial), "-days", "1", "-extfile", "extensions", "-out", label+".pem")
    # A second C100 process has its own key for the same authorized SAN.
    issue("req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
          "-subj", "/CN=renewed", "-keyout", "renewed.key", "-out", "renewed.csr")
    (folder/"extensions").write_text("basicConstraints=critical,CA:FALSE\nextendedKeyUsage=clientAuth\n"
                                     "subjectAltName=DNS:agent.service.test\n")
    issue("x509", "-req", "-in", "renewed.csr", "-CA", "other.pem", "-CAkey", "other.key",
          "-set_serial", "11", "-days", "1", "-extfile", "extensions", "-out", "renewed.pem")
    # Same DNS SAN, client key and purpose as named.pem. The server's
    # own issuer has no authority to grant this client identity.
    issue("x509", "-req", "-in", "client.csr", "-CA", "root.pem", "-CAkey", "root.key",
          "-set_serial", "12", "-days", "1", "-extfile", "extensions", "-out", "untrusted-client.pem")
    issue("pkey", "-in", "leaf.key", "-aes-256-cbc", "-passout", "pass:fixture", "-out", "encrypted.key")


def rejection(stream):
    plain_driver = TRANSFER_SCRIPT.replace(b"net.Tls{", b"net.Driver{").replace(
        b"pull:pull,push:push", b"read:pull,write:push")
    assert project(stream, "--project", plain_driver, status=1).startswith(b"E0400")
    for sig in ("linux_paired(i64 stream)", "linux_paired(i64 client,u64 peer)",
                "linux_file()", "linux_datagram()", "linux_datagram6()", "linux_read(i64 key,slice_mut<u8> data)",
                "linux_write(i64 key,slice<u8> data)", "linux_shutdown(i64 key)",
                "linux_handshake(u64 key)", "linux_finish(i32 key)",
                "linux_pull(i64 key,slice<u8> data)", "linux_push(i64 key,slice_mut<u8> data)"):
        source = f"module invalid; #extern_c i64 {sig}; i32 main(){{return 0;}}"
        assert command([stream, MODE], source.encode(), status=1).startswith(b"E0400")
    assert project(stream, "--linux-loopback-project", APP, status=1).startswith(b"E0400")
    plain = command([stream, "--linux-loopback"],
                    b"module plain; #extern_c i64 linux_listen(); i32 main(){return 0;}")
    assert b"@SSL_" not in plain and b"@OPENSSL_" not in plain
    secure = command([stream, MODE],
                     b"module tls; #extern_c i64 linux_listen(); i32 main(){return 0;}")
    assert b"@c100_import_linux_datagram" not in secure
    assert b"@clien183" not in secure and b"--tls-peer" not in secure
    head, tail = b"module outbound;", b"i32 main(){return 0;}"
    for name, other in (("linux_dial", "linux_mtls_dial"), ("linux_mtls_dial", "linux_dial")):
        dial = f"#extern_c i64 {name}(i64 until,i64 timer);".encode()
        assert command([stream, "--linux-loopback"], head+dial+tail, status=1).startswith(b"E0400")
        for bad in (b"i64 until", b"u64 until,i64 timer", b"i64 until,u64 timer"):
            unit = head+dial.replace(b"i64 until,i64 timer", bad)+tail
            assert command([stream, MODE], unit, status=1).startswith(b"E0400")
        for sig in (other+"(i64 until,i64 timer)", "linux_mtls(i64 until,i64 timer)",
                    "linux_admit(i64 until,i64 timer)", "linux_tls_next(i64 until,i64 timer)", "linux_tls_stop()",
                    "linux_listen()", "linux_listen6()", "linux_connect(i64 a)", "linux_connected(i64 a)",
                    "linux_accept(i64 a)", "linux_paired(i64 a,i64 b)", "linux_peer(i64 until,i64 timer)",
                    "linux_file()", "linux_read(i64 a,slice_mut<u8> b)", "linux_write(i64 a,slice<u8> b)"):
            operation = f"#extern_c i64 {sig};".encode()
            for imports in (operation+dial, dial+operation):
                assert command([stream, MODE], head+imports+tail, status=1).startswith(b"E0400"), sig


def build(folder, name, module, level, tools):
    obj, exe = folder / (name + ".o"), folder / name
    command([tools["C100_LLC"], "-filetype=obj", f"-O={level}", "-o", obj, "-"], module)
    command([tools["C100_LD"], "-e", "_start", "--dynamic-linker", "/lib64/ld-linux-x86-64.so.2",
             "--build-id=none", "--fatal-warnings", "-o", exe, obj,
             "-l:libssl.so.3", "-l:libcrypto.so.3", "-lc"])
    return exe


def run(exe, args=LAUNCH, status=0, trace=False):
    cmd = [exe, *args]
    if trace:
        cmd = [shutil.which("strace"), "-f", "-qq", "-s", "128", "-o", exe.name + ".log", *cmd]
    p = subprocess.run(cmd, input=b"", capture_output=True, timeout=10, cwd=exe.parent, env={"PATH": ""})
    assert p.returncode == status and not p.stdout, (cmd, p.returncode, p.stderr[:400])
    if status != 101:
        assert not p.stderr, p.stderr[:400]
    if trace:
        calls = exe.with_suffix(".log").read_text()
        assert calls.count("execve(") == 1 and "clone(" not in calls and "clone3(" not in calls
        assert calls.count("connect(") == 1
        verify_binds(calls, exe.name == "secure6", 1)
        if exe.name == "secure6":
            assert calls.count('inet_pton(AF_INET6, "::1"') >= 3 and "AF_INET," not in calls
            assert calls.count("IPV6_V6ONLY, [1], 4) = 0") == 2
        else:
            assert calls.count('inet_addr("127.0.0.1")') >= 3
        opened = re.findall(r"\b(?:socket|accept4)\(.*\) += (\d+)$", calls, re.M)
        assert len(opened) == 3
        rest = calls[calls.index("accept4("):]
        for fd in opened:
            assert re.search(rf"\bclose\({fd}\) += 0$", rest, re.M), (fd, rest[-300:])
        if not status:
            assert calls.count(r'"\27\3\3') >= 6
            assert "ping" not in rest and "PING" not in rest


EVENT_LOG = b"""
@events = internal global i64 0
define internal void @record(i64 %id) {
  %old = load i64, ptr @events
  %shift = mul i64 %old, 10
  %next = add i64 %shift, %id
  store i64 %next, ptr @events
  ret void
}
"""


def step_probe(folder, stream, tools):
    # Use the last slot, a detached stream, and a timer. Count table scans,
    # queue resets and provider calls without opening any sockets. Only the
    # one accepted read may touch the provider, even after a retry mismatch.
    module = command([stream, MODE], b"""
module probe;
#extern_c i64 linux_pull(i64 key,slice_mut<u8> data);
i32 main() {
    u8[2] bytes=[67,68];
    #check(linux_pull(0,view_mut(bytes,0,1))== -9);
    #check(linux_pull(14,view_mut(bytes,0,1))== -9);
    #check(linux_pull(15,view_mut(bytes,0,1))== -9);
    #check(linux_pull(16,view_mut(bytes,0,1))== -9);
    #check(linux_pull(17,view_mut(bytes,0,0))== -22);
    #check(linux_pull(17,view_mut(bytes,0,1))== -11);
    #check(linux_pull(17,view_mut(bytes,0,2))== -71);
    #check(bytes[0]==67 && bytes[1]==68);
    return 0;
}
""")
    for original, replacement in [
            (b"call void @platform_args(ptr %stack)", b"""call void @publish_key(i32 0, i64 13, i64 15, i64 2, i64 71, i64 16)
  call void @publish_key(i32 0, i64 14, i64 16, i64 4, i64 72, i64 17)
  call void @publish_key(i32 0, i64 15, i64 17, i64 2, i64 73, i64 18)
  %ssl = getelementptr %Resource, ptr @resources, i64 15, i32 3
  store ptr inttoptr (i64 87 to ptr), ptr %ssl
  %state = getelementptr %Resource, ptr @resources, i64 15, i32 4
  store i32 -1, ptr %state"""),
            (b"%i = call i64 @slots23(", b"call void @record(i64 1)\n  %i = call i64 @slots23("),
            (b"call void @ERR_clear_error()", b"""%length = getelementptr %Resource, ptr @resources, i64 15, i32 5
  %n = load i32, ptr %length
  %saved = icmp eq i32 %n, 1
  %id = select i1 %saved, i64 2, i64 9
  call void @record(i64 %id)"""),
            (b"%r = call i32 @SSL_read(ptr %ssl, ptr %buffer, i32 %size)",
             b"call void @record(i64 3)\n  %r = add i32 0, -1"),
            (b"%why = call i32 @SSL_get_error(ptr %ssl, i32 %rc)",
             b"call void @record(i64 4)\n  %why = add i32 0, 2"),
            (b"call void @exit(i32 %result)", b"""%log = load i64, ptr @events
  %ordered = icmp eq i64 %log, 111112341
  %code = select i1 %ordered, i32 %result, i32 99
  call void @exit(i32 %code)""")]:
        assert module.count(original) == 1, original
        module = module.replace(original, replacement)
    for level in (0, 2):
        run(build(folder, "step", module + EVENT_LOG, level, tools), args=())


def peer_cli_cases(cli, folder, tools, source, exercise, mutual=False, crl=False):
    planner = cli.with_name("c100-plan")
    label = "mutual-client" if mutual else "offline-crl" if crl else "client"
    root = folder / (label+" $root")
    root.mkdir()
    entry = root / "main.c100"
    entry.write_bytes(source)
    lock, pins = folder / (label+".lock"), folder / (label+" pins")
    ca = "trust $file.pem"
    shutil.copyfile(folder/("current.pem" if crl else "root.pem"), folder/ca)
    flag = "--mtls-peer" if mutual else "--tls-peer-crl" if crl else "--tls-peer"
    identity = ("client $chain", "client $key") if mutual else ()
    if mutual:
        shutil.copyfile(folder/"clientAuth.pem", folder/identity[0])
        shutil.copyfile(folder/"client.key", folder/identity[1])
    grant = (flag, ca, "other.test", "4:7f000002:1234", *identity)
    env = dict(tools, PATH=os.environ["PATH"], TMPDIR=str(folder), CC="/missing/cc")

    def plan(words, expected=b""):
        raw = b"\0".join(os.fsencode(word) for word in words)+b"\0\0"
        out = command([planner], raw, status=0 if expected else 2)
        assert out.split() == expected.split(), (words, out)

    def call(*args, status=0, **overrides):
        proc = subprocess.run([cli, *args], cwd=folder, env={**env, **overrides}, timeout=30, capture_output=True)
        assert proc.returncode==status and not proc.stdout, (args, proc.returncode, proc.stderr[:400])
        assert not list(folder.glob(".c100.*"))
        return proc.stderr

    role = b"326" if crl else b"313"
    # Only the index of the CA path goes in the plan. The validated
    # hostname and endpoint occupy the next two original argv positions.
    project = ("--project", root)
    plan(["run", entry, *grant, MODE], b"9 0 0 0 321:4 291 43 8 46 12" if mutual else b"7 0 0 0 "+role+b":4 291 43 8 46 12")
    plan(["run", *project, MODE, *grant, "--locked", pins, "--opt", "2"],
         b"14 3 12 0 44:0 321:6 61 290 43 9 46 12" if mutual else b"12 3 10 0 44:0 "+role+b":6 61 290 43 9 46 12")
    max_host = ".".join(["a"*63]*3+["a"*61])
    plan(["run", entry, MODE, flag, ca, max_host, "6:"+"0"*31+"1:65535", *identity],
         b"9 0 0 0 321:5 291 43 8 46 12" if mutual else b"7 0 0 0 "+role+b":5 291 43 8 46 12")
    for selection in ((entry,), project):
        for args in (["build", *selection, MODE, *grant, "-o", "out"],
                     ["lock", *selection, MODE, *grant, "-o", "out"],
                     ["run", *selection, *grant], ["run", *selection, "--linux-loopback", *grant],
                     ["run", *selection, MODE, *grant[:-1]], ["run", *selection, MODE, *LAUNCH, *grant]):
            plan(args)
        if mutual:
            for index in (4, 5):
                for bad in ("", "--opt", "-o", "--tls-peer"):
                    words = list(grant)
                    words[index] = bad
                    plan(["run", *selection, MODE, *words])
        for more in (grant, LAUNCH, ("--input-file", "f"), ("--input-tcp", "4"),
                     ("--mtls-peer", *grant[1:4], "chain", "key"), ("--tls-peer", *grant[1:4]),
                     ("--tls-peer-crl", *grant[1:4]),
                     ("--mtls-listen", "chain", "key", ca, grant[3]), ("--tls-listen", "chain", "key", grant[3]),
                     ("--tls-serve", "chain", "key", grant[3], "2"), ("--tcp-peer", grant[3]),
                     ("--tcp-listen", grant[3]), ("--tcp-serve", grant[3], "2"), ("--udp-peer", grant[3]),
                     ("--dns-query", grant[3], "name.test", "A"), ("--async", "entry"), ("--require-cert", "main", "proof"),
                     ("--cache", "cache"), ("--print-result",), ("--threads",), ("--c-api",)):
            plan(["run", *selection, MODE, *grant, *more])
            plan(["run", *selection, MODE, *more, *grant])
        for index, bad in ((1, ""), (1, "-o"), (1, "--opt"), (2, ""), (2, "--locked"), (2, "a..b"),
                           (2, "A.test"), (2, "*.site.test"), (2, ".site.test"), (2, "host."),
                           (2, "127.0.0.1"), (2, max_host+"a"), (2, "a"*64), (2, "x-.test"),
                           (3, "4:7f000002:0"), (3, "4:7f000002:1\n"), (3, "4:7F000002:1"),
                           (3, "--tls"), (3, "6:"+"0"*20+"ffff7f000002:1")):
            words = list(grant)
            words[index] = bad
            plan(["run", *selection, MODE, *words])

    call("lock", entry, MODE, "-o", lock)
    call("lock", *project, MODE, "--entry", "-o", pins)
    graph = pins/"main.c100.lock"
    expected = lock.read_bytes()
    assert expected==graph.read_bytes()
    for selection, pin in (((entry,), lock), (project, pins)):
        base = ("run", *selection, MODE)
        # An ambient variable or the local server grant cannot authorize a dial.
        call(*base, "--locked", pin, status=2, tls_peer_slot="1", tls_client="1",
             C100_TLS_PEER=grant[3], C100_MTLS_PEER=grant[3], tls_crl="1", C100_TLS_PEER_CRL=grant[3])
        if crl:
            call(*base, "--tls-peer", *grant[1:4], status=2)
            exercise(cli, options=base, trust="revoked")
        else:
            call(*base, "--tls-peer-crl", *grant[1:4], status=2)
        call(*base, *LAUNCH, status=2)
        if mutual:
            call(*base, "--tls-peer", *grant[1:4], status=2)
            for pair in (("missing", identity[1]), (identity[0], root)):
                err = call(*base, *grant[:4], *pair, status=2, C100_LLC="/absent")
                assert b"expected a readable TLS file" in err
        for missing in ("missing.pem", root):
            err = call(*base, flag, missing, *grant[2:], status=2, C100_LLC="/absent")
            assert b"expected a readable TLS file" in err
        exercise(cli, options=base, trust="trust $file", ok=True)
        locked = (*base, "--locked", pin, "--opt", "2")
        exercise(cli, options=locked, trust="trust $file", ipv6=True, ok=True)
        exercise(cli, options=base, host="localhost")
        assert graph.read_bytes()==lock.read_bytes()==expected

    # An edit during linking must prevent the product from dialing.
    linker = folder / "changing-client"
    linker.write_text('#!/bin/sh\n"$REAL" "$@" || exit 2\nprintf " " >> "$CHANGE"\n')
    linker.chmod(0o700)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.2", 0))
        server.listen(1)
        server.setblocking(False)
        target = "4:7f000002:"+str(server.getsockname()[1])
        for selection, pin in (((entry,), lock), (project, pins)):
            for changed in (entry, lock if pin==lock else graph):
                saved = changed.read_bytes()
                try:
                    call("run", *selection, flag, ca, "other.test", target, *identity, MODE, "--locked", pin,
                         status=2, C100_LD=linker, REAL=tools["C100_LD"], CHANGE=changed)
                    assert changed.read_bytes()==saved+b" "
                finally:
                    changed.write_bytes(saved)
        try:
            server.accept()[0].close()
            raise AssertionError("outbound TLS on a stale graph")
        except BlockingIOError:
            pass
    print(flag, "passed file/project launch, grant isolation, SAN rejection and stale graph checks")


# Keep the actual OpenSSL releases. Check ordered session, context and
# provider cleanup also on failed verification, timeout and cancellation.
def lifecycle(module, sessions=1):
    for i, symbol in enumerate((b"SSL_free", b"SSL_CTX_free", b"OPENSSL_cleanup"), 1):
        call = b"call void @"+symbol+b"("
        assert module.count(call) == 1
        module = module.replace(call, b"call void @record(i64 %d)\n  "%i+call)
    old = b"  call void @tls_cleanup()\n  %n = zext i32 %code to i64"
    assert module.count(old) == 1
    return module.replace(old, b"""  call void @tls_cleanup()
  %events_seen = load i64, ptr @events
  %ordered = icmp eq i64 %events_seen, SESSIONS23
  %exit_code = select i1 %ordered, i32 %code, i32 99
  %n = zext i32 %exit_code to i64""".replace(b"SESSIONS", b"1"*sessions)) + EVENT_LOG


def inbound_session(folder, args, *, family=socket.AF_INET, case="ok", status=0,
                    env=None, trace=False, cli=False, clients=None):
    """Use only local numeric addresses with the disposable test root."""
    import time
    from test_seed_platform import local_pin
    host = "::1" if family == socket.AF_INET6 else "127.0.0.2"
    pin = local_pin(family, host)
    port = int(pin.rsplit(":", 1)[1])
    named = "--mtls-name" in args or "--mtls-serve" in args
    rejected = ("missing", "untrusted", "purpose", "wrong-name", "cn", "wildcard")
    clients = (case,) if clients is None else clients
    log = folder/"tls-server.log"
    launch = [pin if x == "PIN" else x for x in args]
    if trace:
        events = "execve" if cli else "network,poll,close,timerfd_create,openat"
        launch = [shutil.which("strace"), "-f", "-qq", "-s", "512", "-o", log, "-e", events, *launch]
    with subprocess.Popen(launch, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env or {"PATH": ""}) as proc:
        try:
            end = time.monotonic()+(45 if cli else 30 if len(clients)>2 else 8)
            for case in clients:
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                context.load_verify_locations(str(folder/"root.pem"))
                if (named or "--mtls-listen" in args) and case != "missing":
                    chain = {"purpose":"serverAuth", "wrong-name":"another", "cn":"clientAuth", "wildcard":"pattern"}
                    leaf = chain.get(case, "named" if named else "clientAuth")
                    context.load_cert_chain(folder/(leaf+".pem"), folder/"client.key")
                context.maximum_version = (ssl.TLSVersion.TLSv1_2 if case=="legacy"
                                           else ssl.TLSVersion.MAXIMUM_SUPPORTED)
                while proc.poll() is None and time.monotonic()<end:
                    with socket.socket(family, socket.SOCK_STREAM) as raw:
                        raw.settimeout(6)
                        try:
                            raw.connect((host, port))
                        except ConnectionRefusedError:
                            time.sleep(0.01)
                            continue
                        if case in ("stall", "rejected"):
                            assert raw.recv(1) == b""
                        elif case == "plaintext":
                            raw.sendall(b"ping\n")
                            assert b"PING" not in raw.recv(4096)
                        else:
                            name = "other.test" if case == "identity" else "localhost"
                            try:
                                session = context.wrap_socket(raw, server_hostname=name)
                            except ssl.SSLCertVerificationError:
                                assert case == "identity"
                            except ssl.SSLError:
                                assert case=="legacy" or case in rejected
                            else:
                                assert case not in ("identity", "legacy")
                                with session:
                                    assert session.version() == "TLSv1.3" and not session.session_reused
                                    if case in rejected or case=="provider":
                                        # TLS 1.3 can report the client handshake complete
                                        # before a server rejection reaches the client.
                                        try:
                                            assert session.recv(1) == b""
                                        except (ssl.SSLError, ConnectionResetError):
                                            pass
                                        break
                                    session.sendall(b"pi")
                                    if case == "partial":
                                        assert session.recv(1) == b""
                                    elif case != "abrupt":
                                        session.sendall(b"ng")
                                        assert session.recv(2) == b"PI" and session.recv(2) == b"NG"
                                        if case == "ok":
                                            session.unwrap().close()
                                        elif case == "shutdown":
                                            # Do not reply to the close alert.
                                            proc.wait(timeout=6)
                        break
                else:
                    raise AssertionError((launch, proc.poll(), proc.communicate() if proc.poll() is not None else "timeout"))
            out, err = proc.communicate(timeout=6)
            assert proc.returncode == status and not out, (case, launch, status, proc.returncode, out, err[:300])
        finally:
            if proc.poll() is None:
                proc.kill()
    if trace:
        calls = log.read_text()
        if cli:
            passed = [line for line in calls.splitlines() if pin in line]
            assert len(passed) == 2 and '/product"' in passed[1], passed
            mutual = "--mtls-listen" in args
            flag, = [word for word in args if word in ("--mtls-serve", "--mtls-name", "--mtls-listen",
                                                       "--tls-serve", "--tls-listen")]
            ca = ', "ca $file", "agent.service.test"' if named else ', "ca $file"' if mutual else ''
            count = ', "2"' if len(clients)>1 else ''
            assert f'"{flag}", "chain $file", "key $file"{ca}, "{pin}"'+count in passed[1], passed
        else:
            total = len(clients)
            assert "connect(" not in calls and calls.count("accept4(")==total, calls
            assert calls.count("bind(")==calls.count("listen(")==1 and f"htons({port})" in calls, calls
            quota = int(args[-1]) if "--tls-serve" in args or "--mtls-serve" in args else 1
            waited = total<quota and status in (5, 6)
            assert calls.count("getsockname(")==2*total+int(waited), calls
            if family == socket.AF_INET6:
                assert "IPV6_V6ONLY, [1], 4) = 0" in calls
            fd, = re.findall(r"socket\(.*SOCK_STREAM\|SOCK_CLOEXEC\|SOCK_NONBLOCK.*\) += (\d+)", calls)
            peers = re.findall(r"accept4\(.*SOCK_CLOEXEC\|SOCK_NONBLOCK.*\) += (\d+)", calls)
            assert len(peers)==total and fd not in peers
            active = calls[calls.index("accept4("):]
            # OpenSSL's certificate time checks can reuse a released
            # listener descriptor for /etc/localtime. Count that file's
            # lifetime separately and still reject any double close.
            timezone = re.findall(r'openat\(AT_FDCWD, "/etc/localtime", [^)]*\) += (\d+)$', active, re.M)
            assert active.count("close("+fd+")")==1+timezone.count(fd), active
            if fd in timezone:
                assert active.index("close("+fd+")") < active.index('"/etc/localtime"'), active
            # A timer can reuse a retired stream or timezone descriptor.
            assert "EBADF" not in active, active
            timers = re.findall(r"timerfd_create\(.*\) += (\d+)$", active, re.M)
            lifetimes = peers+timers+timezone
            for key in set(lifetimes)-{fd}:
                assert active.count("close("+key+")")==lifetimes.count(key), active
            # Exhaustion closes the private listener before session installation.
            closed = active.index("close("+fd+")")
            assert closed>active.rindex("accept4(")
            assert (closed<active.rindex("getsockname("+peers[-1]+",")) == (quota==total)
    return pin


def server_cli_cases(cli, folder, tools, example, trace, batch=False, mutual=False, named=False):
    planner = cli.with_name("c100-plan")
    label = ("named-batch" if named and batch else "named" if named else
             "mutual" if mutual else "batch" if batch else "server")
    root = folder/(label+" $root")
    root.mkdir()
    entry = root/"main.c100"
    entry.write_bytes(example)
    project = ("--project", root)
    lock, pins = folder/(label+".lock"), folder/(label+" pins")
    flag = ("--mtls-serve" if named and batch else "--mtls-name" if named else
            "--mtls-listen" if mutual else "--tls-serve" if batch else "--tls-listen")
    cert, key = "chain $file", "key $file"
    ca = ("ca $file", "agent.service.test") if named else ("ca $file",) if mutual else ()
    if mutual:
        shutil.copyfile(folder/"other.pem", folder/ca[0])
    shutil.copyfile(folder/"local.pem", folder/cert)
    shutil.copyfile(folder/"leaf.key", folder/key)
    count = ("2",) if batch else ()
    pin = "4:7f000002:9000"
    grant = (flag, cert, key, *ca, pin, *count)
    env = dict(tools, PATH=os.environ["PATH"], TMPDIR=str(folder), CC="/missing/cc")

    def plan(words, expected=b""):
        raw = b"\0".join(os.fsencode(word) for word in words)+b"\0\0"
        out = command([planner], raw, status=0 if expected else 2)
        assert out.split() == expected.split(), (words, out)

    def call(*args, status=0, **overrides):
        proc = subprocess.run([cli, *args], cwd=folder, env={**env, **overrides}, capture_output=True, timeout=45)
        assert proc.returncode == status and not proc.stdout, (args, proc.returncode, proc.stderr[:300])
        return proc.stderr

    if named and batch:
        file_plan = b"10 0 0 0 323:4 291 43 8 46 12"
        graph_plan = b"15 3 13 0 44:0 323:6 61 290 43 9 46 12"
    elif named:
        file_plan = b"9 0 0 0 322:4 291 43 8 46 12"
        graph_plan = b"14 3 12 0 44:0 322:6 61 290 43 9 46 12"
    elif batch or mutual:
        role = b"320" if mutual else b"319"
        file_plan = b"8 0 0 0 "+role+b":4 291 43 8 46 12"
        graph_plan = b"13 3 11 0 44:0 "+role+b":6 61 290 43 9 46 12"
    else:
        file_plan = b"7 0 0 0 317:4 291 43 8 46 12"
        graph_plan = b"12 3 10 0 44:0 317:6 61 290 43 9 46 12"
    plan(["run", entry, *grant, MODE], file_plan)
    plan(["run", *project, MODE, *grant, "--locked", pins, "--opt", "2"], graph_plan)
    for selection in ((entry,), project):
        for args in (["build", *selection, MODE, *grant, "-o", "out"],
                     ["lock", *selection, MODE, *grant, "-o", "out"],
                     ["run", *selection, *grant], ["run", *selection, "--linux-loopback", *grant],
                     ["run", *selection, MODE, *grant[:-1]]):
            plan(args)
        if batch:
            for bad in ("0", "01", "65", "+1", "-1", "2 ", "--opt", "--tls-listen", ""):
                plan(["run", *selection, MODE, *grant[:-1], bad])
        if mutual:
            for bad in ("", "-o", "--tls", "--input-file"):
                plan(["run", *selection, MODE, flag, cert, key, bad, *ca[1:], pin, *count])
        if named:
            for bad in BAD_CLIENT_NAMES:
                plan(["run", *selection, MODE, flag, cert, key, ca[0], bad, pin, *count])
        for extra in (grant, LAUNCH, ("--mtls-serve", cert, key, "other.pem", "agent.test", pin, "2"),
                      ("--mtls-name", cert, key, "other.pem", "agent.test", pin),
                      ("--mtls-listen", cert, key, "other.pem", pin), ("--tls-listen", cert, key, pin), ("--tls-serve", cert, key, pin, "2"),
                      ("--mtls-peer", "root.pem", "localhost", pin, "clientAuth.pem", "client.key"),
                      ("--tcp-serve", pin, "2"), ("--tls-peer", "root.pem", "localhost", pin),
                      ("--tcp-listen", pin), ("--udp-peer", pin), ("--input-file", cert),
                      ("--async", "task"), ("--cache", "cache"), ("--print-result",), ("--threads",)):
            plan(["run", *selection, MODE, *grant, *extra])
            plan(["run", *selection, MODE, *extra, *grant])
        for index, bad in ((1, ""), (1, "--tls"), (1, "-o"), (2, ""), (2, "--opt"), (2, "-x"),
                           (3, "--tls-peer"), (3, "4:00000000:1"), (3, "4:7f000002:0"), (3, "6:"+"0"*32+":1")):
            words = list(grant)
            words[index+len(ca) if index==3 else index] = bad
            plan(["run", *selection, MODE, *words])
    call("lock", entry, MODE, "-o", lock)
    call("lock", *project, MODE, "--entry", "-o", pins)
    graph = pins/"main.c100.lock"
    expected = lock.read_bytes()
    assert expected == graph.read_bytes()
    linker = folder/"changing-server"
    linker.write_text('#!/bin/sh\n"$REAL" "$@" || exit 2\nprintf " " >> "$CHANGE"\n')
    linker.chmod(0o700)
    for selection, snapshot in (((entry,), lock), (project, pins)):
        base = ("run", *selection, MODE)
        call(*base, "--locked", snapshot, status=2, tls_listen_slot="1", tls_batch="1", tls_mutual="1", tls_named="1",
             C100_TLS_LISTEN=pin, C100_TLS_SERVE=pin, C100_MTLS_LISTEN=pin, C100_MTLS_NAME=pin, C100_MTLS_SERVE=pin)
        call(*base, *LAUNCH, status=2)
        if mutual:
            call(*base, "--tls-listen", cert, key, pin, status=2)
            if named:
                call(*base, "--mtls-listen", cert, key, ca[0], pin, status=2)
            if batch:
                call(*base, "--mtls-name", cert, key, *ca, pin, status=2)
                call(*base, "--tls-serve", cert, key, pin, *count, status=2)
            err = call(*base, flag, cert, key, "missing", *ca[1:], pin, *count, C100_LLC="/absent", status=2)
            assert b"expected a readable TLS file" in err
            inbound_session(folder, [cli, *base, flag, cert, key, *ca, "PIN", *count], env=env, cli=True,
                            trace=trace, case="wrong-name" if named else "missing", status=1,
                            clients=("ok", "wrong-name") if batch else None)
        for chain, private in (("missing", key), (cert, root), (root, key), (cert, "missing")):
            err = call(*base, flag, chain, private, *ca, pin, *count, C100_LLC="/absent", status=2)
            assert b"expected a readable TLS file" in err
        for family, options in ((socket.AF_INET, ()), (socket.AF_INET6, ("--locked", snapshot, "--opt", "2"))):
            args = [cli, *base, *options, flag, cert, key, *ca, "PIN", *count]
            target = inbound_session(folder, args, family=family, env=env, cli=True, trace=trace,
                                     clients=("ok", "ok") if batch else None)
            assert graph.read_bytes() == lock.read_bytes() == expected and target.encode() not in expected
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as held:
            held.bind(("127.0.0.2", 0))
            target = "4:7f000002:"+str(held.getsockname()[1])
            for changed in (entry, lock if snapshot == lock else graph):
                saved = changed.read_bytes()
                try:
                    call(*base, "--locked", snapshot, flag, cert, key, *ca, target, *count, status=2,
                         C100_LD=linker, REAL=tools["C100_LD"], CHANGE=changed)
                    assert changed.read_bytes() == saved+b" "
                finally:
                    changed.write_bytes(saved)
    print(flag, "passed installed file and project launches, credential slots and stale graph checks")


def batch_sources():
    text = (ROOT/"docs/seed-tls.md").read_bytes().split(b"## Inbound TLS listener", 1)[1]
    single = text.split(b"```c100\n", 1)[1].split(b"i32 main()", 1)[0]
    body = text.split(b"## Bounded TLS listener", 1)[1].split(b"```c100\n", 1)[1].split(b"```", 1)[0]
    named = text.split(b"## Bounded mutual TLS listener", 1)[1].split(b"```c100\n", 1)[1].split(b"```", 1)[0]
    assert body.replace(b"linux_tls_", b"linux_mtls_").startswith(named)
    shared = single.replace(b"#extern_c i64 linux_admit(i64 until,i64 timer);\n", b"")
    return shared, body, shared.split(b"i64 handle(", 1)[0]+body


def secure_batch(folder, stream, tools, level, trace, cli=None, named=False):
    shared, body, example = batch_sources()
    flag = "--mtls-serve" if named else "--tls-serve"
    identity = ("other.pem", "agent.service.test") if named else ()

    def variant(src):
        return src.replace(b"linux_tls_", b"linux_mtls_") if named else src

    empty = variant(b"module inbound; "+body.split(b"i32 main()", 1)[0]+b"i32 main(){return 0;}")
    for bad in (empty.replace(b"i64 timer", b"u64 timer"), empty.replace(b",i64 timer", b""),
                empty.replace(b"tls_stop()", b"tls_stop(i64 key)"), empty.replace(b"i64 linux", b"u64 linux")):
        assert command([stream, MODE], bad, status=1).startswith(b"E0400")
    assert command([stream, "--linux-loopback"], empty, status=1).startswith(b"E0400")
    assert command([stream, "--modules"], empty, status=1).startswith(b"E0700")
    other_batch = b"linux_tls_" if named else b"linux_mtls_"
    for other in (other_batch+b"next(i64 until,i64 timer)", other_batch+b"stop()",
                  b"linux_mtls(i64 until,i64 timer)", b"linux_mtls_name(i64 until,i64 timer)",
                  b"linux_mtls_dial(i64 until,i64 timer)", b"linux_admit(i64 until,i64 timer)", b"linux_dial(i64 until,i64 timer)",
                  b"linux_next(i64 until,i64 timer)", b"linux_stop()", b"linux_listen()", b"linux_listen6()",
                  b"linux_connect(i64 key)", b"linux_accept(i64 key)", b"linux_paired(i64 x,i64 y)",
                  b"linux_read(i64 key,slice_mut<u8> data)", b"linux_write(i64 key,slice<u8> data)"):
        extra = b"#extern_c i64 "+other+b";"
        for bad in (empty.replace(b"module inbound;", b"module inbound;"+extra), empty+extra):
            assert command([stream, MODE], bad, status=1).startswith(b"E0400")

    def compile_server(label, src, sessions=None):
        ir = project(stream, MODE+"-project", variant(src))
        assert (b"@allow205" in ir)==named and (b"@authz201" in ir)==named
        assert (b"--tls-serve" in ir)!=named and (b"--mtls-serve" in ir)==named
        for name in (b"@servr196", b"@quota199", b"@incom187", flag.encode(), b"@batch_stop"):
            assert name in ir
        for name in (b"call ptr @TLS_client_method(", b"--tls-listen", b"--tls-peer", b"--tcp-serve",
                     b"@c100_import_linux_next", b"@c100_import_linux_write", b"@c100_import_linux_admit"):
            assert name not in ir
        return build(folder, "batch-"+label, ir if sessions is None else lifecycle(ir, sessions), level, tools)

    acquire = b"    if (outcome==0) { outcome=net.with_peer(server,budget); }"
    # Keep the low-level API under direct test for retries and misuse.
    manual = shared+body.split(b"i32 main()", 1)[0]+b"""i32 main() {
    auto server=net.Client{clock:linux_clock,wait:linux_wait,dial:linux_tls_next,
                           close:linux_close,handle:handle};
    auto budget=net.deadline_with(linux_clock,5000,0);
    i64 outcome=net.with_peer(server,budget);
    if (outcome==0) { outcome=net.with_peer(server,budget); }
    i64 stopped=linux_tls_stop();
    if (outcome==0 && stopped==0) { return 0; }
    return 1;
}
"""
    source = manual.replace(b"    i64 stopped=linux_tls_stop();", b"""
    i64 stopped=linux_tls_stop();
    #check(linux_tls_stop()==0 && linux_tls_next(budget.until,0)==-13);
    if (outcome==-13) { return 3; }
    if (outcome==-125) { return 5; }
    if (outcome==-110) { return 6; }
    if (outcome==-24) { return 7; }
    if (outcome==-22) { return 8; }
    if (outcome==-16) { return 9; }""")
    app = compile_server("grant", source)
    cert, key, pin = "local.pem", "leaf.key", "4:7f000002:9000"
    grant = (flag, cert, key, *identity, pin)
    log = folder/"tls-batch-start.log"
    audit = [shutil.which("strace"), "-qq", "-o", log, "-e", "trace=network"] if trace else []
    wrong = (("--tls-serve", cert, key, pin, "2") if named else
             ("--mtls-serve", cert, key, "other.pem", "agent.test", pin, "2"))
    invalid = []
    if named:
        invalid = [(flag, cert, key, "other.pem", bad, pin, "2") for bad in BAD_CLIENT_NAMES]
        invalid.extend((flag, cert, key, path, identity[1], pin, "2") for path in ("", "-o", "missing", key))
    for args in ((), wrong, *invalid, ("--mtls-name", cert, key, *identity, pin),
                 LAUNCH, grant, (*grant, "2", *LAUNCH), ("--tls-listen", cert, key, pin),
                 ("--tls-listen", cert, key, pin, "2"), ("--tcp-serve", pin, "2"),
                 ("--tls-peer", "root.pem", "localhost", pin, "2"),
                 (flag, "missing", key, *identity, pin, "2"), (flag, cert, "root.key", *identity, pin, "2"),
                 (flag, cert, "encrypted.key", *identity, pin, "2"), (flag, cert, "-o", *identity, pin, "2"),
                 (flag, cert, key, *identity, "4:00000000:1", "2"), (flag, cert, key, *identity, "6:"+"0"*32+":1", "2"),
                 *((*grant, n) for n in ("", "0", "01", "65", "+1", "-1", "2 ", "--opt", "100"))):
        result = subprocess.run([*audit, app, *args], cwd=folder, input=b"", capture_output=True, timeout=6, env={"PATH": ""})
        assert result.returncode==2 and not result.stdout, (args, result.returncode, result.stderr[:120])
        if trace:
            assert "bind(" not in log.read_text()

    def exchange(exe, clients=("ok", "ok"), count=2, status=0, family=socket.AF_INET):
        inbound_session(folder, [exe, flag, cert, key, *identity, "PIN", str(count)], clients=clients, trace=trace,
                        family=family, status=status)

    # Exercise the documented service, with the per-connection controls
    # delegated to std.net. The handler only sees established sessions.
    managed = example.replace(b"    if (served.error==0", b"""
    #check(linux_tls_next(budget.until,0)==-13);
    if (served.error!=0) { #check(served.count==1); }
    if (served.error==-125) { return 5; }
    if (served.error==-110) { return 6; }
    if (served.error==0""")
    service = compile_server("service", managed, 2)
    for family in (socket.AF_INET, socket.AF_INET6):
        exchange(service, family=family, count=3)
    exchange(service, ("ok", "plaintext"), count=3, status=1)
    if named:
        for failure in ("missing", "purpose", "wrong-name", "cn", "wildcard"):
            exchange(service, ("ok", failure), count=3, status=1)
    exchange(compile_server("spent", managed, 1), ("ok",), count=1, status=1)
    limited = managed.replace(b"linux_clock,5000,0", b"linux_clock,650,0")
    exchange(compile_server("expiry", limited, 1), ("ok",), status=6)
    armed = managed.replace(b"i32 main()", b"#extern_c i64 linux_timer(i32 ms); i32 main()")
    armed = armed.replace(b"    auto budget=net.deadline_with(linux_clock,5000,0);", b"""
    i64 t=linux_timer(850);
    #check(t>0);
    auto budget=net.deadline_with(linux_clock,5000,t);""")
    armed = armed.replace(b"#check(linux_tls_next(budget.until,0)==-13);",
                          b"#check(linux_tls_next(budget.until,0)==-13 && linux_close(t)==0);")
    active = compile_server("armed", armed, 2)
    for phase in ("stall", "partial", "shutdown"):
        exchange(active, ("ok", phase), status=5)
    checked = compile_server("live", source, 2)
    for family in (socket.AF_INET, socket.AF_INET6):
        exchange(checked, family=family)
    exchange(checked, count=64)
    exchange(app, ("ok",), count=1, status=3)
    for failure in ("legacy", "identity", "plaintext", "abrupt"):
        exchange(checked, ("ok", failure), status=1)
    # The second session must work after a failed handshake on the first.
    retry = source.replace(acquire, b"    #check(outcome!=0); outcome=net.with_peer(server,budget);")
    recovering = compile_server("retry", retry, 2)
    exchange(recovering, ("plaintext", "ok"))
    if named:
        exchange(recovering, ("wrong-name", "ok"))
    timed = source.replace(b"i32 main()", b"#extern_c i64 linux_timer(i32 ms); i32 main()")
    timer = timed.replace(b"auto budget=net.deadline_with(linux_clock,5000,0);", b"""
    i64 t=linux_timer(850);
    #check(t>0);
    auto budget=net.deadline_with(linux_clock,5000,t);""")
    timer = timer.replace(b"i64 stopped=linux_tls_stop();", b"#check(linux_close(t)==0); i64 stopped=linux_tls_stop();")
    timer = timer.replace(b"if (got.error!=0)", b"""
    if (got.error==-125) {
        #check(got.count==2 && request[0]==112 && request[1]==105 && request[2]==0 && request[3]==0);
    }
    if (got.error!=0)""")
    exchange(compile_server("cancel", timer, 1), ("ok",), status=5)
    cancelled = compile_server("time", timer, 2)
    for failure in ("stall", "partial", "shutdown"):
        exchange(cancelled, ("ok", failure), status=5)
    timeout = source.replace(b"linux_clock,5000,0", b"linux_clock,650,0")
    exchange(compile_server("deadline", timeout, 1), ("ok",), status=6)
    changed = source.replace(acquire, b"""
    outcome=linux_tls_next(budget.until+1,0);
    #check(linux_tls_next(budget.until,0)==-13);""")
    exchange(compile_server("changed", changed, 1), ("ok",), status=8)
    changed_timer = timed.replace(acquire, b"""
    i64 t=linux_timer(60000);
    #check(outcome==0 && t>0);
    outcome=linux_tls_next(budget.until,t);
    #check(linux_tls_next(budget.until,0)==-13 && linux_close(t)==0);""")
    exchange(compile_server("changed-timer", changed_timer, 1), ("ok",), status=8)
    busy = source.replace(acquire, b"").replace(b"    i64 outcome=net.with_peer(server,budget);", b"""
    i64 key=linux_tls_next(budget.until,0);
    #check(key>0);
    i64 outcome=linux_tls_next(budget.until,0);
    #check(linux_close(key)==0);""")
    exchange(compile_server("busy", busy, 1), ("rejected",), status=9)
    trap = busy.replace(b"#check(key>0);", b"#check(key==0);")
    exchange(compile_server("trap", trap, 1), ("rejected",), status=101)
    # A full key table retires the rejected socket and listener exactly once.
    full = timed.replace(acquire, b"""
    i64[16] ids=[0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0];
    usize i=0;
    while (i<16) { ids[i]=linux_timer(60000); #check(ids[i]>0); i=i+1; }
    outcome=linux_tls_next(budget.until,0);
    #check(linux_tls_next(budget.until,0)==-13);
    while (i>0) { i=i-1; #check(linux_close(ids[i])==0); }""")
    exchange(compile_server("full", full, 1), ("ok", "rejected"), count=3, status=7)
    # Fail descriptor attachment on the second admission, after the first
    # SSL object was released. A third admission must already be revoked.
    failed = source.replace(b"    i64 stopped=linux_tls_stop();", b"""
    #check(outcome==-71 && linux_tls_next(budget.until,0)==-13);
    i64 stopped=linux_tls_stop();""")
    ir = lifecycle(project(stream, MODE+"-project", variant(failed)), 2)
    attach = b"%r = call i32 @SSL_set_fd(ptr %ssl, i32 %raw)"
    assert ir.count(attach)==1
    ir = ir.replace(attach, b"""%previous = load i64, ptr @events
  %first = icmp eq i64 %previous, 0
  br i1 %first, label %attach, label %failed
attach:
  %r = call i32 @SSL_set_fd(ptr %ssl, i32 %raw)""")
    assert ir.count(b"  ret i1 %bound\n}")==1
    ir = ir.replace(b"  ret i1 %bound\n}", b"  ret i1 %bound\nfailed:\n  ret i1 false\n}")
    exchange(build(folder, "batch-attach", ir, level, tools), ("ok", "rejected"), count=3, status=1)
    loop = source.replace(acquire, b"""
    i32 i=1;
    while (i<64 && outcome==0) { outcome=net.with_peer(server,budget); i=i+1; }
    #check(linux_tls_next(budget.until,0)==-13);""").replace(b"linux_clock,5000,0", b"linux_clock,30000,0")
    exchange(compile_server("limit", loop), ("ok",)*64, count=64)
    if cli:
        server_cli_cases(cli, folder, tools, variant(example), trace, batch=True, mutual=named, named=named)
    print(flag, "passed independent sessions, grant limits, handshake errors, cancellation and cleanup", level)


BAD_CLIENT_NAMES = ("", "*", "--tls", "a..test", "Agent.test", "*.service.test", "127.0.0.1",
                    "::1", "name.", ".name", "a"*64, "a/b", "-name", ".".join(["x"*63]*4))


def server_only(folder, stream, tools, level, trace, cli=None, mutual=False, named=False):
    mutual = mutual or named
    text = (ROOT/"docs/seed-tls.md").read_bytes().split(b"## Inbound TLS listener", 1)[1]
    example = text.split(b"```c100\n", 1)[1].split(b"```", 1)[0]
    entry = b"linux_mtls_name" if named else b"linux_mtls" if mutual else b"linux_admit"
    example = example.replace(b"linux_admit", entry)
    sig = entry+b"(i64 until,i64 timer)"
    empty = b"module inbound; #extern_c i64 "+sig+b"; i32 main(){return 0;}"
    for bad in (empty.replace(b"i64 timer", b"u64 timer"), empty.replace(b",i64 timer", b""),
                empty.replace(b"i64 linux", b"u64 linux")):
        assert command([stream, MODE], bad, status=1).startswith(b"E0400")
    assert command([stream, "--linux-loopback"], empty, status=1).startswith(b"E0400")
    assert command([stream, "--modules"], empty, status=1).startswith(b"E0700")
    others = [op for op in (b"linux_admit", b"linux_mtls", b"linux_mtls_name", b"linux_mtls_dial") if op!=entry]
    for other in (*(op+b"(i64 until,i64 timer)" for op in others),
                  b"linux_tls_next(i64 until,i64 timer)", b"linux_tls_stop()",
                  b"linux_dial(i64 until,i64 timer)", b"linux_incoming(i64 until,i64 timer)",
                  b"linux_peer(i64 until,i64 timer)", b"linux_listen()", b"linux_listen6()",
                  b"linux_connect(i64 key)", b"linux_accept(i64 key)", b"linux_paired(i64 x,i64 y)",
                  b"linux_write(i64 key,slice<u8> data)", b"linux_udp_peer(i64 until,i64 timer)"):
        extra = b"#extern_c i64 "+other+b";"
        for bad in (empty.replace(b"module inbound;", b"module inbound;"+extra), empty+extra):
            assert command([stream, MODE], bad, status=1).startswith(b"E0400")
    source = example.replace(b"if (net.with_peer(server,budget)==0)", b"""
    i64 outcome=net.with_peer(server,budget);
    #check(linux_admit(budget.until,0)==-13);
    if (outcome==-125) { return 5; }
    if (outcome==-110) { return 6; }
    if (outcome==0)""").replace(b"linux_admit", entry)
    module = project(stream, MODE+"-project", source)
    assert b"@servr196" in module and b"@incom187" in module
    assert (b"@authz201" in module) == mutual
    assert (b"--tls-listen" in module)!=mutual and (b"--mtls-listen" in module)==(mutual and not named)
    assert (b"@allow205" in module)==named and (b"--mtls-name" in module)==named
    assert all(b"@c100_import_"+op+b"(" not in module for op in others)
    assert b"call ptr @TLS_client_method(" not in module and b"--tls-peer" not in module
    assert b"@c100_import_linux_incoming" not in module and b"@c100_import_linux_write" not in module
    ca = ("other.pem", "agent.service.test") if named else ("other.pem",) if mutual else ()
    flag = "--mtls-name" if named else "--mtls-listen" if mutual else "--tls-listen"
    cert, key = "local.pem", "leaf.key"
    launch = (flag, cert, key, *ca, "PIN")
    pin = "4:7f000002:9000"
    app = build(folder, "admit", module, level, tools)
    # Invalid startup must never reach bind, including credential failures.
    log = folder/"server-start.log"
    audit = [shutil.which("strace"), "-qq", "-o", log, "-e", "trace=network"] if trace else []
    wrong_grant = ("--tls-listen", cert, key, pin) if mutual else ("--mtls-listen", cert, key, "other.pem", pin)
    bad_ca = [(flag, cert, key, path, *ca[1:], pin) for path in ("missing", "leaf.key", "", "-o")] if mutual else []
    if named:
        bad_ca.extend((flag, cert, key, ca[0], bad, pin) for bad in BAD_CLIENT_NAMES)
        bad_ca.append(("--mtls-listen", cert, key, ca[0], pin))
    else:
        bad_ca.append(("--mtls-name", cert, key, "other.pem", "agent.service.test", pin))
    for args in (*bad_ca, wrong_grant, (), LAUNCH, ("--tls-peer", "root.pem", "localhost", pin), ("--tcp-listen", pin),
                 ("--tls-serve", cert, key, pin, "2"),
                 (flag, cert, key, *ca), (flag, cert, key, *ca, pin, "extra"), (flag, cert, key, *ca, pin, *LAUNCH),
                 (flag, "missing", key, *ca, pin), (flag, cert, "missing", *ca, pin), (flag, cert, "root.key", *ca, pin),
                 (flag, "root.key", key, *ca, pin), (flag, cert, "encrypted.key", *ca, pin),
                 (flag, "", key, *ca, pin), (flag, cert, "-o", *ca, pin),
                 (flag, cert, key, *ca, "4:00000000:9"), (flag, cert, key, *ca, "6:"+"0"*32+":1"),
                 (flag, cert, key, *ca, "4:7f000002:0"), (flag, cert, key, *ca, "4:7f000002:01")):
        p = subprocess.run([*audit, app, *args], cwd=folder, input=b"", capture_output=True, timeout=6, env={"PATH": ""})
        assert p.returncode == 2 and not p.stdout, (args, p.returncode, p.stderr[:120])
        if trace:
            assert "bind(" not in log.read_text()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as held:
        held.bind(("127.0.0.2", 0))
        run(app, (*launch[:-1], "4:7f000002:"+str(held.getsockname()[1])), 1)

    if mutual:
        # Simulate a provider that silently set VERIFY_PEER alone. Even
        # with valid roots this must stop before acquiring a listener.
        mode = b"call i32 @SSL_CTX_get_verify_mode(ptr %context)"
        assert module.count(mode) == 1
        weaker = build(folder, "weak-mode", lifecycle(module.replace(mode, b"add i32 1, 0"), 0), level, tools)
        run(weaker, (*launch[:-1], pin), 2)
        # Require an authentication error before respond, no application
        # bytes, a poisoned key, and exactly one release of every resource.
        denied = source.replace(b"status=respond(key,until,timer);", b"#check(false);").replace(
            b"if (status!=0) { return status; }", b"""if (status!=0) {
        u8[1] sentinel=[123];
        #check(status==-71 && linux_pull(key,view_mut(sentinel,0,1))==-71 && sentinel[0]==123);
        return status;
    }""", 1).replace(b"if (outcome==0)", b"if (outcome==-71) {return 7;} if (outcome==0)")
        rejected = project(stream, MODE+"-project", denied)
        reject = build(folder, "client-denied", lifecycle(rejected), level, tools)
        names = ("wrong-name", "cn", "wildcard") if named else ()
        for fail in ("missing", "untrusted", "purpose", *names):
            roots = "root.pem" if fail == "untrusted" else "other.pem"
            inbound_session(folder, [reject, flag, cert, key, roots, *ca[1:], "PIN"], case=fail, status=7, trace=trace)
        if named:
            # Fail closed before bind if the provider cannot install the
            # DNS name or silently permits a wildcard or CN fallback.
            for statement, result in [
                (b"call ptr @SSL_CTX_get0_param(ptr %ctx)", b"inttoptr i64 0 to ptr"),
                (b"call i32 @X509_VERIFY_PARAM_set1_host(ptr %params, ptr %name, i64 0)", b"add i32 0, 0"),
                (b"call i32 @X509_VERIFY_PARAM_get_hostflags(ptr %params)", b"add i32 2, 0"),
                (b"call i32 @X509_VERIFY_PARAM_get_hostflags(ptr %params)", b"add i32 32, 0")]:
                assert module.count(statement)==1
                fault = build(folder, "bad-san", lifecycle(module.replace(statement, result), 0), level, tools)
                result = subprocess.run([*audit, fault, *launch[:-1], pin], cwd=folder, env={"PATH": ""},
                                        capture_output=True, timeout=6)
                assert (result.returncode,result.stdout,result.stderr)==(2,b"",b"")
                if trace:
                    assert "bind(" not in log.read_text()
        for statement, result in [(b"call ptr @SSL_get0_peer_certificate(ptr %ssl)", b"inttoptr i64 0 to ptr"),
                                  (b"call i64 @SSL_get_verify_result(ptr %ssl)", b"add i64 1, 0")]:
            assert rejected.count(statement) == 1
            fault = build(folder, "client-provider", lifecycle(rejected.replace(statement, result)), level, tools)
            inbound_session(folder, [fault, *launch], case="provider", status=7, trace=trace)
    checked = build(folder, "admit-live", lifecycle(module), level, tools)
    for family in (socket.AF_INET, socket.AF_INET6):
        inbound_session(folder, [checked, *launch], family=family, trace=trace)
    for case in ("legacy", "identity", "plaintext", "abrupt"):
        inbound_session(folder, [checked, *launch], case=case, status=1, trace=trace)
    timeout = source.replace(b"linux_clock,3000,0", b"linux_clock,250,0")
    limited = build(folder, "admit-timeout", project(stream, MODE+"-project", timeout), level, tools)
    inbound_session(folder, [limited, *launch], case="stall", status=6, trace=trace)
    cancelled = source.replace(b"i32 main()", b"#extern_c i64 linux_timer(i32 ms); i32 main()")
    cancelled = cancelled.replace(b"auto budget=net.deadline_with(linux_clock,3000,0);", b"""
    i64 t=linux_timer(800);
    #check(t>0);
    auto budget=net.deadline_with(linux_clock,4000,t);""")
    cancelled = cancelled.replace(b"if (outcome==-125)", b"#check(linux_close(t)==0); if (outcome==-125)")
    cancelled = cancelled.replace(b"if (got.error!=0)", b"""
    if (got.error==-125) {
        #check(got.count==2 && request[0]==112 && request[1]==105 && request[2]==0 && request[3]==0);
    }
    if (got.error!=0)""")
    timed = project(stream, MODE+"-project", cancelled)
    timer = build(folder, "admit-timer", lifecycle(timed), level, tools)
    for case in ("stall", "partial", "shutdown"):
        inbound_session(folder, [timer, *launch], case=case, status=5, trace=trace)
    # No accepted session exists on cancellation before admission.
    before = build(folder, "admit-empty", timed, level, tools)
    from test_seed_platform import local_pin
    run(before, (*launch[:-1], local_pin(socket.AF_INET, "127.0.0.2")), 5)
    if cli:
        server_cli_cases(cli, folder, tools, example, trace, mutual=mutual, named=named)
    print(flag, "passed credentials, exact bind, handshake, partial I/O, cancellation and cleanup", level)


def mutual_pair(folder, stream, tools, source, level, trace, named=False, batch=False):
    """Independent C100 processes sharing only a numeric pin and their public CAs."""
    import time
    from test_seed_platform import local_pin

    text = (ROOT/"docs/seed-tls.md").read_bytes().split(b"## Inbound TLS listener", 1)[1]
    server = text.split(b"```c100\n", 1)[1].split(b"```", 1)[0].replace(b"linux_admit", b"linux_mtls")
    if batch:
        assert named
        server = batch_sources()[2].replace(b"linux_tls_", b"linux_mtls_")
        server = server.replace(b"    if (served.error==0", b"""
    #check(linux_mtls_next(budget.until,0)==-13);
    if (served.error!=0) { #check(served.error==-71 && served.count==1); }
    if (served.error==0""")
    elif named:
        server = server.replace(b"linux_mtls", b"linux_mtls_name")
    client = source.replace(b"if (net.with_peer(io,budget)==0)", b"""
    i64 outcome=net.with_peer(io,budget);
    if (outcome==-111) {return 4;}
    if (outcome==0)""")
    serve = build(folder, "mtls-in", lifecycle(project(stream, MODE+"-project", server), 2 if batch else 1), level, tools)
    out = project(stream, MODE+"-project", client)
    dial = build(folder, "mtls-out", lifecycle(out) if trace else out, level, tools)
    audit = folder/"mtls-server.log"
    peer = folder/"mtls-client.log"

    def observe(log):
        if not trace:
            return []
        log.unlink(missing_ok=True)
        return [shutil.which("strace"), "-qq", "-e", "trace=network,close", "-o", log]

    env = dict(cwd=folder, env={"PATH": ""}, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    flag = "--mtls-serve" if batch else "--mtls-name" if named else "--mtls-listen"
    count = ("3",) if batch else ()
    name = ("agent.service.test",) if named else ()
    if named:
        cases = (("127.0.0.2", "other.pem", "localhost", "named.pem", 0),
                 ("::1", "other.pem", "localhost", "named.pem", 0),
                 ("::1", "other.pem", "localhost", "another.pem", 1),
                 ("127.0.0.2", "other.pem", "localhost", "untrusted-client.pem", 1),
                 ("127.0.0.2", "other.pem", "localhost", "clientAuth.pem", 1))
    else:
        cases = (
            ("127.0.0.2", "other.pem", "localhost", "clientAuth.pem", 0),
            ("::1", "other.pem", "localhost", "clientAuth.pem", 0),
            ("::1", "root.pem", "localhost", "clientAuth.pem", 1),
            ("127.0.0.2", "other.pem", "other.test", "clientAuth.pem", 1),
            ("127.0.0.2", "other.pem", "localhost", "serverAuth.pem", 1))
    for address, ca, host, chain, expected in cases:
        family = socket.AF_INET6 if address=="::1" else socket.AF_INET
        pin = local_pin(family, address)
        with subprocess.Popen([*observe(audit), serve, flag, "local.pem", "leaf.key", ca, *name, pin, *count], **env) as proc:
            try:
                end = time.monotonic()+3
                if trace:
                    while not audit.exists() or not re.search(r"^listen\(.*\) += 0$", audit.read_text(), re.M):
                        assert proc.poll() is None and time.monotonic()<end
                        time.sleep(.005)
                # The grant has spare capacity. std.net retires the service
                # after two successes or the first failed peer.
                clients = [("client.key", chain, expected)]
                if batch:
                    clients.insert(0, ("renewed.key", "renewed.pem", 0))
                for private, leaf, code in clients:
                    while True:
                        result = subprocess.run([*observe(peer), dial, "--mtls-peer", "root.pem", host, pin,
                                                 leaf, private], timeout=6, **env)
                        # With tracing disabled only a refused connect can race
                        # listen. A fresh process needs a fresh explicit grant.
                        if not trace and result.returncode==4 and time.monotonic()<end:
                            assert proc.poll() is None
                            time.sleep(.01)
                            continue
                        assert (result.returncode, result.stdout, result.stderr)==(code, b"", b""), result
                        break
                    if trace:
                        outgoing = peer.read_text()
                        assert outgoing.count("connect(")==outgoing.count("getpeername(")==1
                        assert "SOCK_DGRAM" not in outgoing and "bind(" not in outgoing
                        assert f"htons({pin.rsplit(':',1)[1]})" in outgoing
                assert proc.communicate(timeout=6)==(b"", b"") and proc.returncode==expected, (pin, proc.returncode)
                if trace:
                    incoming = audit.read_text()
                    assert incoming.count("accept4(")==len(clients) and "connect(" not in incoming
                    assert incoming.count("bind(")==incoming.count("listen(")==1
            finally:
                if proc.poll() is None:
                    proc.kill()
    print("C100 mutual TLS peers passed IPv4, IPv6 and certificate rejection checks", flag, level)


def client_only(folder, stream, tools, level, trace, cli=None, mutual=False, crl=False):
    # The shipped walkthrough is the exact application used in this test.
    source = (ROOT/"docs/seed-tls.md").read_bytes().split(b"\n```c100\nmodule client;", 1)[1]
    source = b"module client;"+source.split(b"\n```", 1)[0]+b"\n"
    entry = b"linux_mtls_dial" if mutual else b"linux_dial_crl" if crl else b"linux_dial"
    source = source.replace(b"linux_dial", entry)
    ir = project(stream, MODE+"-project", source)
    assert b"call ptr @TLS_server_method(" not in ir and b"@c100_import_linux_write" not in ir
    assert (b"@creds202" in ir)==mutual and (b"@SSL_get_signature_type_nid" in ir)==mutual
    assert (b"--mtls-peer" in ir)==mutual and (b"--tls-peer" in ir)!=mutual
    assert (b"@revok208" in ir)==crl and (b"@X509_VERIFY_PARAM_set_flags" in ir)==crl
    if crl:
        signature = b"#extern_c i64 linux_dial_crl(i64 until,i64 timer);"
        core = b"module revocation; "+signature+b" i32 main(){return 0;}"
        assert command([stream, "--linux-loopback"], core, status=1).startswith(b"E0400")
        for bad in (b"u64 until,i64 timer", b"i64 until", b"i64 until,i64 timer,i64 extra"):
            wrong = core.replace(b"i64 until,i64 timer", bad)
            assert command([stream, MODE], wrong, status=1).startswith(b"E0400")
        for name in (b"dial", b"mtls_dial", b"admit", b"mtls_name", b"tls_next", b"mtls_next"):
            other = signature.replace(b"dial_crl", name)
            for body in (other+signature, signature+other):
                assert command([stream, MODE], core.replace(signature, body), status=1).startswith(b"E0400")
    app = build(folder, "client", ir, level, tools)
    flag = "--mtls-peer" if mutual else "--tls-peer-crl" if crl else "--tls-peer"
    identity = ("clientAuth.pem", "client.key") if mutual else ()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as unused:
        unused.bind(("127.0.0.2", 0))
        loop = "4:7f000002:"+str(unused.getsockname()[1])
        for host in ("", ".", ".example", "x.", "a..b", "A.test", "a/../b", "a_b", "-x", "x-",
                     "x-.test", "*.site.test", "127.0.0.1", "::1", "a.11", "a"*64, ".".join(["x"*63]*4)):
            run(app, (flag, "root.pem", host, loop, *identity), 2)
        for args in ((), LAUNCH, ("--tcp-peer", loop), (flag, "root.pem", "site.test"),
                     (flag, "root.pem", "site.test", loop, "extra"), (flag, "--tls", "site.test", loop),
                     (flag, "missing.pem", "site.test", loop), (flag, "root.pem", "site.test", "4:00000000:1")):
            run(app, (*args, *identity), 2)
        if crl:
            run(app, ("--tls-peer", "current.pem", "localhost", loop), 2)
            failures = (
                (b"call ptr @SSL_CTX_get0_param(ptr %client)", b"inttoptr i64 0 to ptr"),
                (b"call i32 @SSL_CTX_get_verify_mode(ptr %context)", b"add i32 0, 0"),
                (b"call i32 @X509_VERIFY_PARAM_set_flags(ptr %params, i64 %flags)", b"add i32 0, 0"),
                # Refuse either missing CRL flag, a substituted verification
                # time, or disabled freshness checks on the new context.
                *((b"call i64 @X509_VERIFY_PARAM_get_flags(ptr %params)", b"add i64 0, "+str(n).encode())
                  for n in (4, 8, 14, 2097164)))
            for target, value in failures:
                assert ir.count(target)==1
                faulty = build(folder, "crl-start", lifecycle(ir.replace(target,value),0), level,tools)
                args = (flag, "current.pem", "localhost", loop)
                if trace:
                    calls = folder/"crl-start.log"
                    cmd = [shutil.which("strace"), "-qq", "-o", calls, "-e", "trace=network", faulty, *args]
                    failed = subprocess.run(cmd, cwd=folder, env={"PATH": ""}, capture_output=True, timeout=8)
                    assert (failed.returncode, failed.stdout, failed.stderr)==(2, b"", b"")
                    assert "socket(" not in calls.read_text() and "connect(" not in calls.read_text()
                else:
                    run(faulty, args, 2)
        else:
            run(app, ("--tls-peer-crl", "current.pem", "localhost", loop, *identity), 2)
        basic = ("root.pem", "localhost", loop)
        if mutual:
            prefix = (flag, *basic)
            for args in (("--tls-peer", *basic), prefix, (*prefix, "clientAuth.pem"), (*prefix, *identity, "extra"),
                         (flag, "-o", *basic[1:], *identity), (*prefix, "", "client.key"),
                         (*prefix, "missing", "client.key"), (*prefix, "clientAuth.pem", "missing"),
                         (*prefix, "clientAuth.pem", "leaf.key"), (*prefix, "local.pem", "encrypted.key")):
                run(app, args, 2)
            verify = b"call i32 @SSL_CTX_get_verify_mode(ptr %context)"
            assert ir.count(verify)==1
            weak = lifecycle(ir.replace(verify, b"add i32 0, 0"), 0)
            disabled = build(folder, "weak-client", weak, level, tools)
            run(disabled, (*prefix, *identity), 2)
            if trace:
                # Do not open client credentials on a context that failed
                # to load server trust or report mandatory verification.
                log = folder/"dial-start.log"
                for exe, ca in ((app, "missing.pem"), (disabled, "root.pem")):
                    cmd = [shutil.which("strace"), "-qq", "-o", log, "-e", "trace=network,openat",
                           exe, flag, ca, *basic[1:], *identity]
                    p = subprocess.run(cmd, cwd=folder, env={"PATH": ""}, capture_output=True, timeout=8)
                    assert (p.returncode,p.stdout,p.stderr)==(2,b"",b"")
                    calls = log.read_text()
                    assert ca in calls and not any(path in calls for path in identity)
                    assert "socket(" not in calls and "connect(" not in calls
        else:
            run(app, ("--mtls-peer", *basic, "clientAuth.pem", "client.key"), 2)

    def exercise(exe, cert="wrong", host="other.test", trust=None, ok=False, ipv6=False,
                 legacy=False, stall=False, blocked=False, options=(), request=True, denied=False):
        if trust is None:
            trust = "current" if crl else "root"
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(folder/(cert+".pem"), folder/"leaf.key")
        if mutual:
            ctx.num_tickets = 0
        if mutual and request:
            ctx.verify_mode = ssl.CERT_REQUIRED
            ctx.load_verify_locations(str(folder/"other.pem"))
        if legacy:
            ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        names = []
        ctx.set_servername_callback(lambda sock, name, context: names.append(name))
        family = socket.AF_INET6 if ipv6 else socket.AF_INET
        address = "::1" if ipv6 else "127.0.0.2"
        with socket.socket(family, socket.SOCK_STREAM) as server:
            server.bind((address, 0))
            server.listen(1)
            server.settimeout(30 if options else 5)
            target = ("6:" if ipv6 else "4:")+socket.inet_pton(family, address).hex()
            target += ":"+str(server.getsockname()[1])
            pair = ("client $chain", "client $key") if mutual and options else identity
            args = [exe, *options, flag, trust+".pem", host, target, *pair]
            env = {"PATH": ""}
            if options:
                env = dict(tools, PATH=os.environ["PATH"], TMPDIR=str(folder), CC="/missing/cc")
            if trace:
                log = folder/"client.trace"
                flags = ["-f", "-s", "512", "-e", "execve"] if options else ["-s", "128"]
                args = [shutil.which("strace"), "-qq", *flags, "-o", log, *args]
            with subprocess.Popen(args, cwd=folder, env=env) as child:
                with server.accept()[0] as conn:
                    conn.settimeout(5)
                    if stall or blocked:
                        data = bytearray()
                        while part := conn.recv(4096):
                            data.extend(part)
                            assert len(data)<16384
                        if blocked:
                            assert not data
                        else:
                            assert data.startswith(b"\x16\x03") and b"ping" not in data
                    elif denied:
                        with ctx.wrap_socket(conn, server_side=True) as tls:
                            assert tls.recv(1)==b""
                    elif ok:
                        with ctx.wrap_socket(conn, server_side=True) as tls:
                            assert tls.version()=="TLSv1.3"
                            if mutual:
                                expected = ssl.PEM_cert_to_DER_cert((folder/"clientAuth.pem").read_text())
                                assert tls.getpeercert(binary_form=True)==expected
                            data = b""
                            while len(data)<4:
                                part = tls.recv(4-len(data))
                                assert part
                                data += part
                            assert data == b"ping"
                            tls.sendall(b"PING")
                            tls.unwrap().close()
                        assert names == [host]
                    else:
                        try:
                            with ctx.wrap_socket(conn, server_side=True):
                                raise AssertionError("unexpected authenticated exchange")
                        except ssl.SSLError:
                            pass
                        if not legacy:
                            assert names == [host]
                assert child.wait(timeout=5) == (0 if ok or stall or blocked else 1)
            if trace and options:
                # After the CLI, only the launched product sees the grant.
                children = [line for line in log.read_text().splitlines() if "execve(" in line and " = 0" in line]
                passed = [line for line in children[1:] if any(v in line for v in (target, host, trust+".pem", flag, *pair))]
                assert len(passed)==1 and '/product"' in passed[0], passed
                suffix = ', "client $chain", "client $key"' if mutual else ''
                assert f'"{flag}", "{trust}.pem", "{host}", "{target}"'+suffix in passed[0]
                assert any("--linux-loopback-tls-project-locked" in line for line in children)
            elif trace:
                calls = log.read_text()
                assert calls.count("connect(")==1 and "bind(" not in calls and "listen(" not in calls
                assert "SOCK_DGRAM" not in calls and "leaf.key" not in calls
                dial = calls[calls.index("connect("):]
                fd, = re.findall(r"^connect\((\d+),", dial, re.M)
                assert dial.count("close("+fd+")")==1 and "ping" not in dial and "PING" not in dial

    if cli:
        peer_cli_cases(cli, folder, tools, source, exercise, mutual, crl)
    exercise(app, ok=True)
    # Also check stream use after an authentication failure.
    repeated = source.replace(b"auto start=net.TlsControl", b"#check("+entry+b"(until,0)==-13); auto start=net.TlsControl")
    def instrument(label, program):
        unit = project(stream, MODE+"-project", program)
        return build(folder, label, lifecycle(unit), level, tools)
    repeated = repeated.replace(b"if (status!=0) { return status; }", b"""if (status!=0) {
        #check(status==-71);
        u8[1] denied=[91];
        #check(linux_pull(key,view_mut(denied,0,1))==-71 && denied[0]==91);
        #check(linux_push(key,view(denied,0,1))==-71);
        return status;
    }""")
    probe = instrument("peer-life", repeated)
    # Use a different authenticated DNS identity over IPv6. No resolver.
    exercise(probe, cert="local", host="localhost", ipv6=True, ok=True)
    exercise(probe, trust="other")
    exercise(probe, host="localhost")
    exercise(probe, cert="cn", host="localhost")
    exercise(probe, cert="wildcard", host="node.site.test")
    exercise(probe, legacy=True)
    if crl:
        for trust in ("root", "revoked", "mismatch", "expired", "early", "invalid-crl"):
            exercise(probe, trust=trust)
        exercise(probe, cert="chain", trust="chain-good", ok=True)
        for trust in ("chain-bad", "chain-leaf", "chain-missing", "current"):
            exercise(probe, cert="chain", trust=trust)
    if mutual:
        # No client signature permits no application data, even if the
        # provider accepted the server chain and returned handshake success.
        exercise(probe, request=False, denied=True)
        signature = b"call i32 @SSL_get_signature_type_nid(ptr %ssl, ptr %nid)"
        assert ir.count(signature)==1
        for result in (b"add i32 0, 0", b"add i32 0, 1"):
            fault = lifecycle(ir.replace(signature, result))
            exercise(build(folder, "signature", fault, level, tools), denied=True)
        mutual_pair(folder, stream, tools, source, level, trace)
        mutual_pair(folder, stream, tools, source, level, trace, named=True)
        mutual_pair(folder, stream, tools, source, level, trace, named=True, batch=True)

    marker = b"    auto start=net.TlsControl"
    before, _ = source.split(marker, 1)
    after = source[source.index(b"i32 main()"):]
    denied = before+b"""    u8[1] bytes=[42];
    #check(linux_push(key,view(bytes,0,1))==-71);
    #check(linux_handshake(key)==-71);
    #check(linux_pull(key,view_mut(bytes,0,1))==-71 && bytes[0]==42);
    return 0;
}
"""+after
    exercise(instrument("peer-denied", denied), blocked=True)
    # Stall after ClientHello and require cancellation on an actual wait.
    pending = source[:source.index(b"    i64 status=net.tls_complete")]+b"""    i64 wake=linux_timer(100);
    #check(wake>0);
    #check(net.tls_complete(start,key,net.Budget{until:until,timer:wake})==-125);
    #check(linux_close(wake)==0);
    #check(net.tls_complete(start,key,net.deadline_with(linux_clock,20,0))==-110);
    return 0;
}
#extern_c i64 linux_timer(i32 ms);
"""+after
    exercise(instrument("peer-stalled", pending), stall=True)


def teardown_probe(folder, stream, tools):
    # Keep the emitted slot table, publication, revocation and actual buffer
    # cleansing. Replace only process entry, provider handles and Linux close.
    module = command([stream, MODE],
                     b"module probe; #extern_c i64 linux_listen(); i32 main(){return 0;}")
    for name in (b"SSL_free", b"SSL_CTX_free", b"OPENSSL_cleanup"):
        call = b"call void @" + name + b"("
        assert module.count(call) == 1
        module = module.replace(call, b"call void @probe_" + name + b"(")

    def substitute(signature, body):
        nonlocal module
        first = module.index(signature + b" {") + len(signature) + 2
        module = module[:first] + body + module[module.index(b"\n}", first):]

    # Record revocation, both close attempts, both context releases and
    # provider shutdown in that order. The first close fails with EINTR.
    # Repeat with aliased contexts to check that only one release occurs.
    module += EVENT_LOG + b"""
define internal void @probe_SSL_free(ptr %handle) {
  %slot = getelementptr %Resource, ptr @resources, i64 0, i32 3
  %session = load ptr, ptr %slot
  %detached = icmp eq ptr %session, null
  %key = call i64 @slot_key(i32 0, i64 0)
  %revoked = icmp eq i64 %key, 0
  %valid = icmp eq ptr %handle, inttoptr (i64 87 to ptr)
  %active = load i1, ptr @tls_started
  %gone = and i1 %detached, %revoked
  %ready = and i1 %gone, %valid
  %id = select i1 %ready, i64 1, i64 9
  %event = select i1 %active, i64 9, i64 %id
  call void @record(i64 %event)
  ret void
}
define internal void @probe_SSL_CTX_free(ptr %handle) {
  %id = ptrtoint ptr %handle to i64
  call void @record(i64 %id)
  ret void
}
define internal void @probe_OPENSSL_cleanup() {
  call void @record(i64 6)
  ret void
}
"""
    substitute(b"define internal i64 @retire_fd(i32 %depth, i64 %fd)", b"""
  %first = getelementptr %Resource, ptr @resources, i64 0, i32 6, i64 0
  %last = getelementptr i8, ptr %first, i64 16383
  %a = load i8, ptr %first
  %b = load i8, ptr %last
  %bytes = or i8 %a, %b
  %clean = icmp eq i8 %bytes, 0
  %id = sub i64 %fd, 69
  %event = select i1 %clean, i64 %id, i64 9
  call void @record(i64 %event)
  %fail = icmp eq i64 %fd, 71
  %status = select i1 %fail, i64 -4, i64 0
  ret i64 %status""")
    substitute(b"define void @c100_start(ptr %stack) noreturn", b"""
  call void @tls_cleanup()
  store i1 true, ptr @tls_started
  store ptr inttoptr (i64 4 to ptr), ptr @tls_ca
  store ptr inttoptr (i64 5 to ptr), ptr @tls_server
  call void @publish_key(i32 0, i64 0, i64 1, i64 2, i64 71, i64 2)
  call void @publish_key(i32 0, i64 1, i64 2, i64 4, i64 72, i64 3)
  %slot = getelementptr %Resource, ptr @resources, i64 0, i32 3
  store ptr inttoptr (i64 87 to ptr), ptr %slot
  %first = getelementptr %Resource, ptr @resources, i64 0, i32 6, i64 0
  %last = getelementptr i8, ptr %first, i64 16383
  store i8 1, ptr %first
  store i8 2, ptr %last
  call void @tls_cleanup()
  call void @tls_cleanup()
  store i1 true, ptr @tls_started
  store ptr inttoptr (i64 4 to ptr), ptr @tls_ca
  store ptr inttoptr (i64 4 to ptr), ptr @tls_server
  call void @tls_cleanup()
  %log = load i64, ptr @events
  %ordered = icmp eq i64 %log, 12345646
  %client = load ptr, ptr @tls_ca
  %server = load ptr, ptr @tls_server
  %a = icmp eq ptr %client, null
  %b = icmp eq ptr %server, null
  %empty = and i1 %a, %b
  %ok = and i1 %ordered, %empty
  %status = select i1 %ok, i32 0, i32 99
  call void @exit(i32 %status)
  unreachable""")
    for level in (0, 2):
        run(build(folder, "teardown", module, level, tools), args=())


def startup_failures(folder, module, level, tools, trace):
    # Keep the unmodified C100 policy, substituting one failing provider
    # primitive per program. Startup errors must precede all application I/O.
    for name, statement, result in [
            ("init", "call i32 @OPENSSL_init_ssl(i64 %flags, ptr null)", "add i32 0, 0"),
            ("client", "call ptr @SSL_CTX_new(ptr %cm)", "inttoptr i64 0 to ptr"),
            ("server", "call ptr @SSL_CTX_new(ptr %sm)", "inttoptr i64 0 to ptr"),
            ("min", "call i64 @SSL_CTX_ctrl(ptr %ctx, i32 123, i64 %version, ptr null)", "add i64 0, 0"),
            ("max", "call i64 @SSL_CTX_ctrl(ptr %ctx, i32 124, i64 %version, ptr null)", "add i64 0, 0"),
            ("match", "call i32 @SSL_CTX_check_private_key(ptr %server)", "add i32 0, -1"),
            ("tickets", "call i32 @SSL_CTX_set_num_tickets(ptr %server, i64 %count)", "add i32 0, 2")]:
        assert module.count(statement.encode()) == 1, name
        ir = module.replace(statement.encode(), result.encode())
        exe = build(folder, "startup-" + name, ir, level, tools)
        if not trace:
            run(exe, status=2)
            continue
        log = folder / (exe.name + ".trace")
        cmd = [shutil.which("strace"), "-qq", "-o", log, exe, *LAUNCH]
        p = subprocess.run(cmd, input=b"", capture_output=True, timeout=10, cwd=folder, env={"PATH": ""})
        assert (p.returncode, p.stdout, p.stderr) == (2, b"", b""), (name, p)
        calls = log.read_text()
        assert "socket(" not in calls and "connect(" not in calls
        # Even the first file operation requires two configured contexts.
        if name in ("init", "client", "server", "min", "max"):
            assert not re.search(r'^open(?:at)?\(.*"(?:root\.pem|local\.pem|leaf\.key)"', calls, re.M)
        else:
            assert re.search(r'^open(?:at)?\(.*"leaf\.key"', calls, re.M)


def setup_failures(folder, module, level, tools, trace):
    # Keep the real connect, slot table, session policy and teardown.
    # Simulate one provider failure at a time at its ABI boundary.
    for fault, original, failed in [
            ("new", b"%ssl = call ptr @SSL_new(ptr %context)", b"%ssl = inttoptr i64 0 to ptr"),
            ("attach", b"%r = call i32 @SSL_set_fd(ptr %ssl, i32 %raw)", b"%r = add i32 0, 0"),
            ("host", b"%name = call i32 @SSL_set1_host(ptr %ssl, ptr @tls_host)", b"%name = add i32 0, 0"),
            ("sni", b"%sni = call i64 @SSL_ctrl(ptr %ssl, i32 55, i64 0, ptr @tls_host)", b"%sni = add i64 0, 0")]:
        assert module.count(original) == 1
        exe = build(folder, "setup-" + fault, module.replace(original, failed), level, tools)
        run(exe)
        if trace:
            log = folder / (exe.name + ".trace")
            p = subprocess.run([shutil.which("strace"), "-qq", "-o", log, exe, *LAUNCH],
                               input=b"", cwd=folder, capture_output=True, timeout=10, env={"PATH": ""})
            assert (p.returncode, p.stdout, p.stderr) == (0, b"", b""), (fault, p)
            calls = log.read_text()
            sockets = re.findall(r"^socket\(AF_INET, .*\) += (\d+)$", calls, re.M)
            assert len(sockets) == 2 and len(set(sockets)) == 2
            after = calls[calls.index("connect("):]
            assert "accept4(" not in after and "sendto(" not in after
            closes = re.findall(r"^close\((\d+)\) += 0$", after, re.M)
            assert [fd for fd in closes if fd in sockets] == sockets[::-1], (fault, after[-480:])
            assert "EBADF" not in after


def cli_cases(cli, folder, tools, audit):
    # The planner consumes argv as NUL-separated fields. It emits fixed
    # actions and indices only, even for names containing shell syntax.
    planner = cli.with_name("c100-plan")
    root = folder / "deps $ dir"
    root.mkdir()
    shutil.copyfile(NETWORK / "frames.c100", root / "frames.c100")
    source = folder / "secure.c100"
    source.write_bytes(APP)
    lock = folder / "tls lock"
    product = folder / "tls app"
    credentials = ("--tls", "ca $file", "server ' chain", "key\nfile")
    for src, dst in zip(LAUNCH[1:], credentials[1:]):
        shutil.copyfile(folder / src, folder / dst)
    base = ("--root", root, MODE)
    pin = ("--locked", lock)

    def plan(argv, expected):
        data = b"\0".join(os.fsencode(value) for value in argv) + b"\0\0"
        out = command([planner], data, status=0 if expected else 2)
        assert out.split() == expected.split(), (argv, out)

    plan(["run", source, *credentials, "--root", root, *pin, MODE, "--opt", "2"],
         b"13 8 10 0 45:4 282:5 283:6 43 9 46 12")
    plan(["build", source, MODE, *pin, "-o", product], b"7 0 5 7 43 8 46 11")
    plan(["lock", source, MODE, "-o", lock], b"5 0 0 5 44 11")
    for args in [
        ["run", source, MODE], ["run", source, *credentials],
        ["run", source, "--linux-loopback", *credentials],
        ["run", source, MODE, *credentials, *credentials],
        ["run", source, MODE, "--tls", "ca", "chain", "--print-result"],
        ["run", source, MODE, "--tls", "", "chain", "key"],
        ["build", source, MODE, *credentials, "-o", product],
        ["lock", source, MODE, *credentials, "-o", lock],
        ["check", source, MODE], ["interpret", source, MODE],
    ]:
        plan(args, b"")
    for flags in ([MODE], ["--linux-loopback"], ["--c-api"], ["--async", "go"],
                  ["--input-file"], ["--input-tcp"], ["--input-hex", "00"],
                  ["--stdin"], ["--print-result"]):
        plan(["build", source, MODE, "-o", product, *flags], b"")
    project = ("--project", root)
    pins = folder / "project pins"
    graph = ("--locked", pins)
    plan(["run", *project, *credentials, *graph, MODE, "--opt", "2"],
         b"12 3 9 0 44:0 45:5 282:6 283:7 61 290 43 9 46 12")
    plan(["build", *project, MODE, *graph, "-o", product], b"8 3 6 8 44:0 61 290 43 8 46 11")
    plan(["lock", *project, "--entry", MODE, "-o", pins], b"7 3 0 7 44:0 66 68 237")
    plan(["lock", *project, MODE, "--entry", "--verify", pins], b"7 3 7 0 44:0 68 237")
    for length in (1, 2, 3):
        plan(["run", source, MODE, *credentials[:length]], b"")
        plan(["run", *project, MODE, *credentials[:length]], b"")
    for args in [
        ["run", *project, MODE], ["run", *project, *credentials],
        ["run", *project, "--linux-loopback", *credentials],
        ["run", *project, MODE, "--tls", "ca", "chain", "--locked", pins],
        ["run", *project, MODE, "--tls", "", "chain", "key"],
        ["run", *project, MODE, *credentials, *credentials],
        ["run", *project, MODE, *credentials, "--input-file", source],
        ["build", *project, MODE, *credentials, "-o", product],
        ["lock", *project, MODE, "-o", pins],
        ["lock", *project, "--entry", MODE, *credentials, "-o", pins],
        ["check", *project, "--entry", MODE], ["interpret", *project, MODE],
    ]:
        plan(args, b"")
    for flags in ([MODE], ["--linux-loopback"], ["--async", "go"], ["--stdin"],
                  ["--input-file"], ["--input-tcp"], ["--input-hex", "00"], ["--c-api"],
                  ["--print-result"], ["--cache", root], ["--require-cert", "main", lock]):
        plan(["build", *project, MODE, "-o", product, *flags], b"")

    def invoke(*args, status=0, trace=False, **overrides):
        env = dict(tools, PATH=os.environ["PATH"], TMPDIR=str(folder), CC="/missing/cc")
        env.update(overrides)
        cmd = [cli, *args]
        if trace:
            cmd = [shutil.which("strace"), "-qq", "-f", "-s", "500", "-o", "commands",
                   "-e", "trace=execve", *cmd]
        p = subprocess.run(cmd, capture_output=True, cwd=folder, env=env, timeout=20)
        assert p.returncode == status and not p.stdout, (cmd, p.returncode, p.stderr[:400])
        if not status:
            assert not p.stderr, p.stderr[:400]
        assert not list(folder.glob(".c100.*")), args
        if trace:
            calls = (folder / "commands").read_text().splitlines()
            children = [line for line in calls if "execve(" in line and " = 0" in line]
            assert any("--linux-loopback-tls-project-locked" in line for line in children), children
            assert any("-l:libssl.so.3" in line and "-l:libcrypto.so.3" in line for line in children)
            products = [line for line in children if re.search(r'execve\("[^"]*/product"', line)]
            assert len(products) == 1, children
            names = ("ca $file", "server ' chain", r"key\nfile")
            for line in children[1:]:
                if line == products[0]:
                    assert '"--tls"' in line and all(name in line for name in names), line
                else:
                    assert all(name not in line for name in names), line
        return p.stderr

    invoke("lock", source, *base, "-o", lock)
    original = lock.read_bytes()
    invoke("build", source, *base, "-o", product)
    run(product, credentials)
    invoke("build", source, *base, *pin, "--opt", "2", "-o", product)
    run(product, credentials)
    image = product.read_bytes()
    for value in credentials[1:]:
        assert os.fsencode(value) not in image and os.fsencode(value) not in original
    invoke("run", source, *credentials, *pin, *base, "--opt", "2", trace=audit)
    invoke("run", source, *base, *credentials)
    invoke("run", source, *base, *pin, "--tls", "other.pem", "local.pem", "leaf.key", status=1)
    invoke("run", source, *base, *pin, "--tls", "root.pem", "wrong.pem", "leaf.key", status=1)
    invoke("run", source, *base, "--tls", "missing", "local.pem", "leaf.key", status=2)
    invoke("run", source, *base, "--tls", "root.pem", "local.pem", root, status=2)
    invoke("run", source, *base, *credentials, "--input-file", source, status=2)
    invoke("build", source, "--root", root, "--linux-loopback", "-o", product, status=1)
    invoke("build", source, *base, *pin, "-o", product, status=2, C100_LD="/missing/ld")
    assert product.read_bytes() == image
    # Both forms must produce the same graph and executable. A reviewed
    # graph alone never selects the OpenSSL link or authorizes plaintext.
    entry = root / "main.c100"
    entry.write_bytes(APP)
    invoke("lock", *project, MODE, "--entry", "-o", pins)
    assert (pins / "main.c100.lock").read_bytes() == original
    invoke("lock", *project, MODE, "--entry", "--verify", pins, PATH="")
    invoke("build", *project, MODE, "-o", product)
    run(product, credentials)
    invoke("build", *project, MODE, *graph, "--opt", "2", "-o", product)
    assert product.read_bytes() == image
    invoke("run", *project, *credentials, *graph, MODE, "--opt", "2", trace=audit)
    invoke("run", *project, MODE, *credentials)
    for ca, chain in (("other.pem", "local.pem"), ("root.pem", "wrong.pem"), ("root.pem", "cn.pem")):
        invoke("run", *project, MODE, *graph, "--tls", ca, chain, "leaf.key", status=1)
    invoke("run", *project, MODE, "--tls", "missing", "local.pem", "leaf.key", status=2)
    invoke("run", *project, MODE, "--tls", "root.pem", "local.pem", root, status=2)
    invoke("build", *project, *graph, "-o", product, status=1)
    invoke("build", *project, "--linux-loopback", *graph, "-o", product, status=1)
    invoke("build", *project, MODE, *graph, "-o", product, status=2, C100_LD="/missing/ld")
    entry.write_bytes((NETWORK / "loopback.c100").read_bytes())
    refused = folder / "refused"
    invoke("lock", *project, MODE, "--entry", "-o", refused, status=1)
    assert not refused.exists()
    invoke("build", *project, MODE, "-o", product, status=1)
    entry.write_bytes(APP)
    # Even after a successful TLS link, changing the entry suppresses
    # execution and preserves the previous executable.
    linker = folder / "changing linker"
    linker.write_text('#!/bin/sh\n"$REAL" "$@" || exit 2\nprintf " " >> "$CHANGE"\n')
    linker.chmod(0o700)
    for cmd, extra in (("run", credentials), ("build", ("-o", product))):
        invoke(cmd, *project, *graph, MODE, *extra, C100_LD=linker, REAL=tools["C100_LD"],
               CHANGE=entry, status=2)
        assert entry.read_bytes() == APP + b" " and product.read_bytes() == image
        entry.write_bytes(APP)
    (root / "frames.c100").write_bytes((root / "frames.c100").read_bytes() + b"\n")
    for args in (("lock", *project, "--entry", MODE, "--verify", pins),
                 ("build", *project, MODE, *graph, "-o", product),
                 ("run", *project, MODE, *graph, *credentials)):
        assert invoke(*args, status=1).startswith(b"E0304 ")
    assert (pins / "main.c100.lock").read_bytes() == original
    err = invoke("build", source, *base, *pin, "-o", product, status=1)
    assert err.startswith(b"E0304 "), err
    assert product.read_bytes() == image and lock.read_bytes() == original
    print("Direct TLS CLI passed project lock, provider selection, credential isolation and rollback")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stream", type=Path, required=True)
    parser.add_argument("--zero", type=Path)
    parser.add_argument("--cli", type=Path)
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    if args.zero:
        command([args.zero, "check", NETWORK / "secure.c100", "--json"])
        with tempfile.TemporaryDirectory(dir=ROOT / "build") as directory:
            src = Path(directory) / "script.c100"
            src.write_bytes(TRANSFER_SCRIPT)
            assert command([args.zero, "run", src, "--print-result"]) == b"0\n"
    rejection(args.stream)
    tools = tool_env()
    cases = {"secure": APP, "stalled": variant(STALLED), "pending": variant(PENDING),
             "prefix": variant(PREFIX), "truncated": variant(TRUNCATED), "trap": variant(b" #check(false); return false;")}
    cases["cancelled"] = variant(CANCELLED)
    assert project(args.stream, "--interpret-project", TRANSFER_SCRIPT) == b"0\n"
    scripted = project(args.stream, "--project", TRANSFER_SCRIPT)
    cases["secure6"] = APP.replace(b"linux_listen(", b"linux_listen6(")
    setup = APP.replace(b"if (status==0) { return 0; }", b"if (status==-71) { return 0; }")
    assert setup != APP
    setup_module = project(args.stream, MODE+"-project", setup)
    modules = {name: project(args.stream, MODE+"-project", source) for name, source in cases.items()}
    modules["bad-clock"] = malformed_clock(args.stream, MODE)
    with tempfile.TemporaryDirectory(prefix="C100 TLS ") as name:
        folder = Path(name)
        credentials(folder)
        crl_bundles(folder)
        teardown_probe(folder, args.stream, tools)
        step_probe(folder, args.stream, tools)
        if args.cli:
            cli_cases(args.cli.resolve(), folder, tools, args.trace)
        for level in (0, 2):
            command([compile_module(folder, "scripted", scripted, level, tools)[1]])
            client_only(folder, args.stream, tools, level, args.trace, args.cli.resolve() if args.cli and level==0 else None)
            client_only(folder, args.stream, tools, level, args.trace, args.cli.resolve() if args.cli and level==0 else None, mutual=True)
            client_only(folder, args.stream, tools, level, args.trace, args.cli.resolve() if args.cli and level==0 else None, crl=True)
            server_only(folder, args.stream, tools, level, args.trace, args.cli.resolve() if args.cli and level==0 else None)
            server_only(folder, args.stream, tools, level, args.trace, args.cli.resolve() if args.cli and level==0 else None, mutual=True)
            server_only(folder, args.stream, tools, level, args.trace, args.cli.resolve() if args.cli and level==0 else None, named=True)
            secure_batch(folder, args.stream, tools, level, args.trace, args.cli.resolve() if args.cli and level==0 else None)
            secure_batch(folder, args.stream, tools, level, args.trace, args.cli.resolve() if args.cli and level==0 else None, named=True)
            startup_failures(folder, modules["secure"], level, tools, args.trace)
            setup_failures(folder, setup_module, level, tools, args.trace)
            apps = {name: build(folder, name, ir, level, tools) for name, ir in modules.items()}
            app = apps["secure"]
            run(apps["bad-clock"])
            run(app, ("--tls-peer", "root.pem", "localhost", "6:"+"0"*31+"1:1"), 2)
            run(app, trace=args.trace)
            run(apps["prefix"], trace=args.trace)
            run(apps["secure6"], trace=args.trace)
            run(apps["secure6"], ("--tls", "other.pem", "local.pem", "leaf.key"), 1, trace=args.trace)
            run(apps["secure6"], ("--tls", "root.pem", "wrong.pem", "leaf.key"), 1)
            for other in ("stalled", "pending", "truncated", "cancelled"):
                run(apps[other])
            run(apps["trap"], status=101, trace=args.trace)
            run(app, ("--tls", "other.pem", "local.pem", "leaf.key"), 1, trace=args.trace)
            for cert in ("wrong.pem", "cn.pem"):
                run(app, ("--tls", "root.pem", cert, "leaf.key"), 1)
            for invalid in ((), LAUNCH[:-1], LAUNCH + ("extra",), ("--input-file", *LAUNCH[1:]),
                            ("--tls", "missing.pem", *LAUNCH[2:]), (*LAUNCH[:-1], "other.key"),
                            (*LAUNCH[:-1], "encrypted.key")):
                run(app, invalid, 2)
    print("Direct TLS 1.3 loopback and pinned clients, trust, SAN, cancellation and no plaintext fallback passed at O0 and O2")


if __name__ == "__main__":
    main()
