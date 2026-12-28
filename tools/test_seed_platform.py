"""Check direct loopback programs with no C frontend, host or socket adapter."""
import argparse
import os
from pathlib import Path
import re
import resource
import shutil
import subprocess
import tempfile

from test_seed_stream import ROOT, command, compile_module, tool_env

NETWORK = ROOT / "examples/network"
MODE = "--linux-loopback"
APP = (NETWORK / "loopback.c100").read_bytes()
UDP = (NETWORK / "datagrams.c100").read_bytes()
TRANSPORT = (NETWORK / "transport.c100").read_bytes()
FRAMES = (NETWORK / "frames.c100").read_bytes()
BUNDLE = b"\0".join((APP, TRANSPORT, FRAMES))
PACKETS = b"\0".join((UDP, TRANSPORT, FRAMES))
DNS = (NETWORK / "dns.c100").read_bytes()
RESOLVER = b"\0".join(((NETWORK / "resolver.c100").read_bytes(), TRANSPORT, DNS))

# Independent wire fixtures. Reject every truncated prefix and mutations
# to echoed fields, compression pointers, type, class and answer length.
DNS_CHECKS = b"""module wire;
import dns;
i32 main() {
    u8[9] host=[110,111,100,101,46,116,101,115,116];
    u8[27] ask=[18,52,1,0,0,1,0,0,0,0,0,0,4,110,111,100,101,4,116,101,115,116,0,0,1,0,1];
    u8[44] packet=[18,52,133,0,0,1,0,1,0,0,0,0,4,110,111,100,101,4,116,101,115,116,0,0,1,0,1,
                   192,12,0,1,0,1,0,0,0,60,0,4,127,0,0,1,99];
    auto ok=dns.answer(view(ask,0,27),view(packet,0,43));
    #check(ok.error==0 && ok.address==2130706433 && ok.ttl==60);
    usize i=0;
    while (i<43) {
        auto bad=dns.answer(view(ask,0,27),view(packet,0,i));
        #check(bad.error==-74 && bad.address==0 && bad.ttl==0);
        if (i<33 || i==37 || i==38) {
            packet[i]=packet[i]+1;
            auto changed=dns.answer(view(ask,0,27),view(packet,0,43));
            #check(changed.error==-74);
            packet[i]=packet[i]-1;
        }
        i=i+1;
    }
    auto extra=dns.answer(view(ask,0,27),view(packet,0,44));
    #check(extra.error==-74);
    packet[28]=27;
    auto cycle=dns.answer(view(ask,0,27),view(packet,0,43));
    #check(cycle.error==-74);
    packet[0]=0;
    #check(dns.respond(view(ask,0,27),view(host,0,9),2130706433,60,view_mut(packet,0,42))==0);
    #check(packet[0]==0);
    #check(dns.respond(view(ask,0,27),view(host,0,9),2130706433,60,view_mut(packet,0,44))==43);
    #check(packet[43]==99);
    ask[12]=192;
    #check(dns.respond(view(ask,0,27),view(host,0,9),2130706433,60,view_mut(packet,0,44))==0);
    i=0;
    while (i<256) {
        ask[12]=cast<u8>(i);
        auto fuzz=dns.answer(view(ask,0,27),view(packet,0,43));
        #check((i==4 && fuzz.error==0) || (i!=4 && fuzz.error==-74));
        i=i+1;
    }
    ask[0]=0;
    #check(dns.query(view(host,0,9),4660,view_mut(ask,0,26))==0 && ask[0]==0);
    host[0]=45;
    #check(dns.query(view(host,0,9),4660,view_mut(ask,0,27))==0);
    host[0]=110;
    host[3]=46;
    #check(dns.query(view(host,0,9),4660,view_mut(ask,0,27))==0);
    host[3]=101;
    #check(dns.query(view(host,0,9),4660,view_mut(ask,0,27))==27);
    i=0;
    while (i<27) {
        if (i!=2 && i!=7) { #check(ask[i]==packet[i]); }
        i=i+1;
    }
    return 0;
}
""" + b"\0" + DNS


def declarations(source):
    return b"\n".join(line for line in source.splitlines() if line.startswith(b"#extern_c "))


# Every handle is checked against both identity and operation. Repeat past
# RLIMIT_NOFILE so leaking a descriptor on a full table also fails the test.
RESOURCES = b"module limits;\n" + declarations(APP) + b"""
i32 main() {
    #check(linux_close(0)==-9 && linux_close(-1)==-9 && linux_close(3)==-9);
    #check(linux_timer(-1)==-22 && linux_timer(0)==-22 && linux_timer(60001)==-22);
    #check(linux_file()==-13);
    i64 listener=linux_listen();
    #check(listener>0 && linux_accept(listener)==-11);
    #check(linux_wait(listener,0,0,-1)==-22 && linux_wait(listener,0,0,60001)==-22);
    #check(linux_wait(listener,0,2,0)==-22 && linux_wait(listener,0,1,0)==-9);
    #check(linux_wait(listener,listener,0,0)==-9);
    #check(linux_connected(listener)==-9 && linux_shutdown(listener)==-9);
    u8[1] scratch=[99];
    #check(linux_read(listener,view_mut(scratch,0,1))==-9 && scratch[0]==99);
    #check(linux_write(listener,view(scratch,0,1))==-9);
    #check(linux_read(listener,view_mut(scratch,0,0))==-22);
    #check(linux_write(listener,view(scratch,0,0))==-22);
    #check(linux_close(listener)==0);
    i64 last=listener;
    i64[16] timers=[0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0];
    i32 round=0;
    while (round<64) {
        usize i=0;
        while (i<16) {
            timers[i]=linux_timer(60000);
            #check(timers[i]>last);
            last=timers[i];
            i=i+1;
        }
        #check(linux_close(listener)==-9 && linux_close(0)==-9);
        #check(linux_connect(last)==-9 && linux_accept(last)==-9);
        #check(linux_wait(last,0,0,0)==-9 && linux_timer(100)==-24);
        #check(linux_read(last,view_mut(scratch,0,1))==-9 && scratch[0]==99);
        while (i>0) {
            i=i-1;
            #check(linux_close(timers[i])==0 && linux_close(timers[i])==-9);
        }
        round=round+1;
    }
    return 0;
}
"""

# Use three different endpoints. A wrong peer consumes exactly one packet
# without exposing its bytes. An invalid key never reaches the receive.
DATAGRAMS = b"module messages;\n" + declarations(UDP) + b"""
#extern_c i64 linux_listen();
#extern_c i64 linux_read(i64 key, slice_mut<u8> bytes);
#extern_c i64 linux_write(i64 key, slice<u8> bytes);
#extern_c i64 linux_shutdown(i64 key);
i32 main() {
    i64 server=linux_datagram();
    i64 peer=linux_datagram();
    i64 other=linux_datagram();
    i64 listener=linux_listen();
    #check(server>0 && peer>0 && other>0 && listener>0);
    u8[3] payload=[1,2,3];
    u8[3] buffer=[7,8,9];
    #check(linux_send(listener,server,view(payload,0,3))==-9);
    #check(linux_send(peer,listener,view(payload,0,3))==-9);
    #check(linux_recv(listener,peer,view_mut(buffer,0,3))==-9);
    #check(linux_wait(server,0,0,1)==-110 && linux_wait(server,0,1,0)==0);
    #check(linux_wait(server,peer,0,0)==-9);
    #check(linux_read(server,view_mut(buffer,0,3))==-9);
    #check(linux_write(server,view(payload,0,3))==-9 && linux_shutdown(server)==-9);
    #check(linux_recv(server,peer,view_mut(buffer,0,3))==-11);
    #check(linux_send(other,server,view(payload,0,3))==3);
    #check(linux_send(peer,server,view(payload,0,3))==3);
    #check(linux_send(peer,server,view(payload,1,2))==1);
    #check(linux_close(other)==0 && linux_close(other)==-9);
    i64 replacement=linux_datagram();
    #check(replacement>other);
    #check(linux_recv(server,other,view_mut(buffer,0,3))==-9);
    #check(linux_send(peer,other,view(payload,0,3))==-9);
    #check(linux_recv(server,peer,view_mut(buffer,0,3))==-13);
    #check(buffer[0]==7 && buffer[1]==8 && buffer[2]==9);
    #check(linux_recv(server,peer,view_mut(buffer,0,2))==-90);
    #check(buffer[0]==7 && buffer[1]==8 && buffer[2]==9);
    #check(linux_recv(server,peer,view_mut(buffer,1,3))==1);
    #check(buffer[0]==7 && buffer[1]==2 && buffer[2]==9);
    #check(linux_send(peer,server,view(payload,0,1))==1);
    #check(linux_recv(server,peer,view_mut(buffer,0,0))==-90);
    #check(linux_send(peer,server,view(payload,0,0))==0);
    #check(linux_recv(server,peer,view_mut(buffer,0,0))==0);
    #check(linux_wait(server,0,0,0)==-11);
    #check(linux_close(server)==0 && linux_close(peer)==0);
    #check(linux_close(replacement)==0 && linux_close(listener)==0);
    return 0;
}
"""

def ipv6(source):
    return source.replace(b"linux_datagram(", b"linux_datagram6(").replace(
        b"linux_listen(", b"linux_listen6(")


# Reject incompatible families before any I/O. The queued packet must
# still be available after an attempt to read it with the wrong peer.
MIXED = b"module mixed;\n" + declarations(UDP) + b"""
#extern_c i64 linux_datagram6();
i32 main() {
    i64 v4=linux_datagram();
    i64 v6=linux_datagram6();
    i64 other=linux_datagram6();
    #check(v4>0 && v6>0 && other>0);
    u8[1] msg=[42];
    u8[1] saved=[71];
    #check(linux_send(v4,v6,view(msg,0,1))==-97);
    #check(linux_send(v6,v4,view(msg,0,1))==-97);
    #check(linux_send(other,v6,view(msg,0,1))==1);
    #check(linux_recv(v6,v4,view_mut(saved,0,1))==-97 && saved[0]==71);
    #check(linux_recv(v6,other,view_mut(saved,0,1))==1 && saved[0]==42);
    #check(linux_close(other)==0 && linux_close(v4)==0 && linux_close(v6)==0);
    return 0;
}
"""

# Test host injects a setsockopt failure on every socket. A leaked fd
# would hit the 32-descriptor limit before this loop finishes.
V6_FAILURE = b"module denied;\n" + declarations(ipv6(APP)) + b"""
i32 main() {
    i32 i=0;
    while (i<48) { #check(linux_listen6()==-1); i=i+1; }
    return 0;
}
"""

# Deterministic short writes, partial failure and oversized counts exercise
# the same C100 policy independently of the host's TCP buffering choices.
SCRIPTED = b"""module scripted;
import transport;
i64 clock() { return 7; }
i64 wait(i64 key, i64 timer, i32 direction, i32 timeout) {
    if (timeout!=13) { return -5; }
    return 0;
}
i64 read(i64 key, slice_mut<u8> bytes) {
    if (bytes.len==1) { return -110; }
    bytes[0]=42;
    return 1;
}
i64 write(i64 key, slice<u8> bytes) {
    if (key==2) { return 9; }
    if (key==3) { return 0; }
    if (cast<usize>(bytes[0])!=bytes.len) { return -5; }
    return 1;
}
i32 main() {
    auto driver=transport.Driver{clock:clock,wait:wait,read:read,write:write};
    auto budget=transport.deadline(driver,13,0);
    #check(budget.until==20);
    #check(transport.ready(driver,1,transport.Budget{until:7,timer:0},0)==-110);
    #check(transport.ready(driver,1,transport.deadline(driver,0,0),0)==-22);
    u8[4] bytes=[4,3,2,1];
    auto sent=transport.write_all(driver,1,view(bytes,0,4),4,budget);
    #check(sent.count==4 && sent.error==0);
    auto oversized=transport.write_all(driver,2,view(bytes,0,4),4,budget);
    #check(oversized.count==0 && oversized.error==-5);
    auto stuck=transport.write_all(driver,3,view(bytes,0,4),4,budget);
    #check(stuck.count==0 && stuck.error==-5);
    auto partial=transport.read_exact(driver,1,view_mut(bytes,0,4),budget);
    #check(partial.count==3 && partial.error==-110 && !partial.eof);
    #check(bytes[0]==42 && bytes[1]==42 && bytes[2]==42 && bytes[3]==1);
    return 0;
}
""" + b"\0" + TRANSPORT


READ = b"""module app;
#extern_c i64 linux_read(i64 key, slice_mut<u8> data);
i32 main() {
    u8[1] a=[1];
"""


def refusals(stream):
    for signature in (
        "i64 linux_open()", "i64 linux_listenX()", "i64 xinux_listen()",
        "u64 linux_listen()", "i64 linux_listen(i32 port)",
        "i64 linux_timer(i64 duration)", "i64 linux_connect(u64 fd)",
        "i64 linux_read(i64 fd,slice<u8> data)",
        "i64 linux_write(i64 fd,slice_mut<u8> data)",
        "i64 linux_write(i64 fd,slice<u32> data)",
        "i64 linux_wait(i64 fd,i64 timer,i32 direction,i64 timeout)",
        "i64 linux_datagram6(i64 fd)", "i64 linux_listen6(i32 port)", "i64 linux_listen60()",
        "u64 linux_datagram6()", "i64 linux_datagram(i32 port)", "i64 linux_recv(i64 fd,slice_mut<u8> data)",
        "i64 linux_send(i64 fd,u64 peer,slice<u8> data)",
        "i64 linux_send(i64 fd,i64 peer,slice_mut<u8> data)",
        "i64 linux_recv(i64 fd,i64 peer,slice<u8> data)",
    ):
        source = f"module app; #extern_c {signature}; i32 main(){{return 0;}}"
        err = command([stream, MODE], source.encode(), status=1)
        assert err.startswith(b"E0400"), (signature, err)
    prefix = b"module app; #extern_c i64 linux_listen(); "
    for source in (
        prefix + b"#pure i64 f(){return linux_listen();} i32 main(){return 0;}",
        b"module app; i32 main(){return 0;}",
        (ROOT / "examples/parallel/batch.c100").read_bytes().replace(b"module batch;", prefix),
    ):
        assert command([stream, MODE], source, status=1).startswith(b"E0600")
    for source, code in (
        (READ + b"auto b=view(a,0,1); i64 n=linux_read(1,view_mut(a,0,1)); "
                b"return cast<i32>(b[0]);}", b"E0500"),
        (READ + b"i64 n=linux_read(1,view(a,0,1)); return 0;}", b"E0400"),
        (prefix + b"#terminates i64 f(){return linux_listen();} i32 main(){return 0;}", b"E0700"),
        ((ROOT / "examples/async.c100").read_bytes().replace(b"module async;", prefix)
         + b"\ni32 main(){return 0;}", b"E0600"),
    ):
        err = command([stream, MODE], source, status=1)
        assert err.startswith(code), (source, err)
    assert command([stream, "--modules"], BUNDLE, status=1).startswith(b"E0700")


def limit_descriptors():
    resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))


def run(*args, status=0):
    p = subprocess.run(args, capture_output=True, timeout=10, env={"PATH": ""},
                       preexec_fn=limit_descriptors)
    assert p.returncode == status and not p.stdout, (args, p.returncode, p.stderr[:500])
    if not status:
        assert not p.stderr, p.stderr


def exercise(folder, app):
    path = folder / "one request.bin"
    run(app)
    for payload, code in ((b"\4ping", 0), (b"\4pin", 1), (b"\4ping!", 1), (b"\4pong", 1)):
        path.write_bytes(payload)
        run(app, "--input-file", path, status=code)
        assert path.read_bytes() == payload
    for bad in (folder, folder / "absent", folder / "symlink", folder / "fifo"):
        run(app, "--input-file", bad, status=2)
    run(app, path, status=2)
    run(app, "--file", path, status=2)
    run(app, "--input-file", path, path, status=2)


def verify_family(calls, v6, transport, minimum):
    family = "AF_INET6" if v6 else "AF_INET"
    assert calls.count(f"socket({family}, SOCK_{transport}|SOCK_CLOEXEC|SOCK_NONBLOCK") == 2
    if v6:
        assert calls.count("IPV6_V6ONLY, [1], 4) = 0") == 2
        assert calls.count('inet_pton(AF_INET6, "::1"') >= minimum
        assert "AF_INET," not in calls
    else:
        assert calls.count('inet_addr("127.0.0.1")') >= minimum
        assert "AF_INET6" not in calls


def trace(folder, app, v6=False):
    log = folder / "calls"
    path = folder / "one request.bin"
    path.write_bytes(b"\4ping")
    run(shutil.which("strace"), "-qq", "-f", "-o", log, app, "--input-file", path)
    calls = log.read_text()
    assert calls.count("execve(") == 1 and not re.search(r"\b(?:clone3?|vfork|fork)\(", calls)
    verify_family(calls, v6, "STREAM", 3)
    assert "timerfd_create(CLOCK_MONOTONIC" in calls
    assert calls.count("MSG_NOSIGNAL") == 6 and calls.count("SHUT_WR") == 2
    opened = re.findall(r"\b(?:open|socket|accept4|timerfd_create)\(.*\) += (\d+)$", calls, re.M)
    closed = re.findall(r"\bclose\((\d+)\) += 0$", calls, re.M)
    assert len(opened) == 5 and sorted(opened) == sorted(closed), (opened, closed)


def trace_packets(folder, app, count, v6=False):
    log = folder / "packets"
    run(shutil.which("strace"), "-qq", "-f", "-o", log, app)
    calls = log.read_text()
    verify_family(calls, v6, "DGRAM", 8)
    assert calls.count("bind(") == 2
    assert calls.count("sendto(") == count and calls.count("recvfrom(") == count
    assert calls.count("MSG_TRUNC") == count and calls.count("MSG_NOSIGNAL") == count
    assert calls.count("execve(") == 1 and "open(" not in calls and "openat(" not in calls
    opened = re.findall(r"\b(?:socket|timerfd_create)\(.*\) += (\d+)$", calls, re.M)
    closed = re.findall(r"\bclose\((\d+)\) += 0$", calls, re.M)
    assert len(opened) == 3 and sorted(opened) == sorted(closed), (opened, closed)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stream", required=True, type=Path)
    parser.add_argument("--zero", type=Path)
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    tools = tool_env()
    if args.zero:
        for name in ("loopback.c100", "datagrams.c100", "resolver.c100"):
            command([args.zero, "check", NETWORK / name, "--json"])
    refusals(args.stream)
    app = command([args.stream, MODE], BUNDLE)
    assert b"define internal i64 @c100_import_linux_listen" in app
    assert b"define i32 @main(" not in app and b"declare i64 @c100_import_" not in app
    packets = command([args.stream, MODE], PACKETS)
    wire = command([args.stream, "--modules"], DNS_CHECKS)
    resolver = command([args.stream, MODE], RESOLVER)
    datagrams = command([args.stream, MODE], DATAGRAMS)
    resources = command([args.stream, MODE], RESOURCES)
    bounds = command([args.stream, MODE], READ + b"i64 n=linux_read(1,view_mut(a,0,2)); return 0;}")
    scripted = command([args.stream, "--modules"], SCRIPTED)
    v6 = [command([args.stream, MODE], ipv6(source))
          for source in (BUNDLE, PACKETS, RESOLVER, DATAGRAMS, RESOURCES)]
    mixed = command([args.stream, MODE], MIXED)
    denied = command([args.stream, MODE], V6_FAILURE)
    assert command([args.stream, "--modules"], ipv6(BUNDLE), status=1).startswith(b"E0700")
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        (folder / "symlink").symlink_to("one request.bin")
        os.mkfifo(folder / "fifo")
        for level in (0, 2):
            def build(label, ir):
                return compile_module(folder, label, ir, level, tools)[1]

            assert command([build("bounds", bounds)], status=101).startswith(b"T0006")
            run(build("scripted", scripted))
            run(build("resources", resources))
            run(build("messages", datagrams))
            run(build("wire", wire))
            dns = build("resolver", resolver)
            run(dns)
            udp = build("udp", packets)
            run(udp)
            exe = build("loopback", app)
            exercise(folder, exe)
            run(build("mixed", mixed))
            tcp6, udp6, dns6, messages6, resources6 = [
                build("ipv6-" + str(i), ir) for i, ir in enumerate(v6)]
            exercise(folder, tcp6)
            for program in (udp6, dns6, messages6, resources6):
                run(program)
            if args.trace:
                log = folder / "setup"
                run(shutil.which("strace"), "-qq", "-o", log, "-e", "inject=setsockopt:error=EPERM",
                    build("denied", denied))
                calls = log.read_text()
                assert calls.count("INJECTED") == calls.count("close(") == 48 and "bind(" not in calls
                trace(folder, tcp6, True)
                trace_packets(folder, udp6, 3, True)
                trace_packets(folder, dns6, 4, True)
                trace(folder, exe)
                trace_packets(folder, udp, 3)
                trace_packets(folder, dns, 4)
    print("Checked C100 IPv4 and IPv6 TCP and UDP loopback, DNS, read-only grant, deadlines and cancellation at O0 and O2")


if __name__ == "__main__":
    main()
