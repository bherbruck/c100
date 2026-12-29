"""Check direct networking programs with no C frontend, host or socket adapter."""
import argparse
import os
from pathlib import Path
import re
import resource
import shutil
import socket
import subprocess
import tempfile

from test_seed_stream import ROOT, command, compile_module, tool_env

NETWORK = ROOT / "examples/network"
MODE = "--linux-loopback"
APP = (NETWORK / "loopback.c100").read_bytes()
UDP = (NETWORK / "datagrams.c100").read_bytes()
RESOLVER = (NETWORK / "resolver.c100").read_bytes()


def project(stream, mode, source, status=0):
    # Real installed standard modules require the trusted source root on
    # descriptor 4. A client bundle may never supply its own std modules.
    with tempfile.TemporaryDirectory() as tmp:
        entry = Path(tmp) / "input.c100"
        entry.write_bytes(source)
        return command(["/bin/sh", "-c", 'exec "$1" "$2" < "$3" 3< "$4" 4< "$5"',
                        "network", stream, mode, entry, NETWORK, ROOT], status=status)

# Independent wire fixtures. Reject every truncated prefix and mutations
# to echoed fields, compression pointers, type, class and answer length.
DNS_CHECKS = (NETWORK.parent / "wire.c100").read_bytes()


def dns_limits():
    # Exercise both the 256-byte boundary and the longest valid name.
    name = b".".join([b"a" * 63] * 3 + [b"b" * 30])
    return b"""
module wire_limits;
import std.dns;

bool unchanged(slice<u8> data) {
    usize i=0;
    while (i<data.len) {
        if (data[i]!=42) { return false; }
        i=i+1;
    }
    return true;
}

i32 main() {
    u8[222] name=[%s];
    u8[240] ask=[%s];
    u8[256] reply=[%s];
    // Merge two maximal labels. No header or prefix may escape.
    name[63]=97;
    #check(dns.query(view(name,0,222),65535,view_mut(ask,0,240))==0);
    #check(unchanged(view(ask,0,240)));
    name[63]=46;
    #check(dns.query(view(name,0,222),65535,view_mut(ask,0,240))==240);
    #check(ask[0]==255 && ask[1]==255 && ask[12]==63 && ask[76]==63);
    #check(ask[140]==63 && ask[204]==30 && ask[235]==0 && ask[239]==1);

    // One byte too short or a TTL with the high bit set.
    #check(dns.respond(view(ask,0,240),view(name,0,222),4045620583,2147483647,view_mut(reply,0,255))==0);
    #check(unchanged(view(reply,0,256)));
    #check(dns.respond(view(ask,0,240),view(name,0,222),4045620583,2147483648,view_mut(reply,0,256))==0);
    #check(unchanged(view(reply,0,256)));
    #check(dns.respond(view(ask,0,240),view(name,0,222),4045620583,2147483647,view_mut(reply,0,256))==256);
    #check(reply[246]==127 && reply[247]==255 && reply[248]==255 && reply[249]==255);
    #check(reply[252]==241 && reply[253]==35 && reply[254]==69 && reply[255]==103);
    auto ok=dns.answer(view(ask,0,240),view(reply,0,256));
    #check(ok.error==0 && ok.ttl==2147483647 && ok.address==4045620583);

    reply[2]=129;
    reply[3]=128;
    auto strict=dns.answer(view(ask,0,240),view(reply,0,256));
    auto recursive=dns.resolver_answer(view(ask,0,240),view(reply,0,256));
    #check(strict.error==-74 && recursive.error==0 && recursive.address==ok.address);
    reply[3]=0;
    auto ambiguous=dns.resolver_answer(view(ask,0,240),view(reply,0,256));
    #check(ambiguous.error==-74 && ambiguous.address==0 && ambiguous.ttl==0);
    // An authoritative negative response fits exactly the question.
    name[221]=99;
    #check(dns.respond(view(ask,0,240),view(name,0,222),1,2,view_mut(reply,0,240))==240);
    auto miss=dns.answer(view(ask,0,240),view(reply,0,240));
    #check(miss.error==-2 && miss.address==0 && miss.ttl==0);

    reply[2]=129;
    reply[3]=131;
    auto negative=dns.resolver_answer(view(ask,0,240),view(reply,0,240));
    #check(negative.error==-2 && negative.address==0 && negative.ttl==0);

    u8[254] longest=[%s];
    u8[272] request=[%s];
    u8[300] packet=[%s];
    dns.Address6 address=[32,1,13,184,4,5,6,7,8,9,10,11,12,13,14,255];
    #check(dns.query6(view(longest,0,254),1,view_mut(request,0,272))==0);
    #check(dns.query6(view(longest,0,253),1,view_mut(request,0,270))==0);
    #check(unchanged(view(request,0,272)));
    #check(dns.query6(view(longest,0,253),1,view_mut(request,0,272))==271 && request[271]==42);
    #check(dns.respond6(view(request,0,271),view(longest,0,253),address,1,view_mut(packet,0,298))==0);
    #check(dns.respond6(view(request,0,271),view(longest,0,253),address,2147483648,view_mut(packet,0,300))==0);
    #check(unchanged(view(packet,0,300)));
    #check(dns.respond6(view(request,0,271),view(longest,0,253),address,2147483647,view_mut(packet,0,300))==299);
    #check(packet[299]==42);
    auto found=dns.answer6(view(request,0,271),view(packet,0,299));
    #check(found.error==0 && found.ttl==2147483647 && found.address[15]==255);
    packet[3]=128;
    auto exact=dns.answer6(view(request,0,271),view(packet,0,299));
    auto available=dns.resolver_answer6(view(request,0,271),view(packet,0,299));
    #check(exact.error==-74 && available.error==0 && available.address[15]==255);
    packet[2]=129;
    auto short_reply=dns.resolver_answer6(view(request,0,271),view(packet,0,298));
    #check(short_reply.error==-74 && short_reply.ttl==0 && short_reply.address[15]==0);
    return 0;
}
""" % tuple(",".join(map(str, data)).encode() for data in (
        name, b"*" * 240, b"*" * 256, name + b"b" * 32, b"*" * 272, b"*" * 300))


def declarations(source):
    return b"\n".join(line for line in source.splitlines() if line.startswith(b"#extern_c "))


# A deterministic clock independent of scheduling. Each call consumes
# and immediately releases one timer key. The tested resource sequence
# advances by one per installation. Keep actual kernel waits generous
# and prequeue every input before scripting the readiness boundary.
LATE = b"module late;\nimport std.net;\n" + declarations(APP) + b"""
#extern_c i64 linux_datagram();
#extern_c i64 linux_send(i64 local,i64 peer,slice<u8> bytes);
#extern_c i64 linux_recv(i64 local,i64 peer,slice_mut<u8> bytes);
i64 tick(){
    i64 key=linux_timer(60000);
    #check(key>0 && linux_close(key)==0);
    return key*1000;
}
i64 file_clock(){
    i64 key=linux_file();
    if(key<0){return key;}
    #check(linux_close(key)==0);
    return 7;
}
i64 reverse(){return 1000000-tick();}
i64 stop(i64 key,i64 timer,i32 direction,i32 ms){return -125;}
i64 interrupt(i64 key,i64 timer,i32 direction,i32 ms){
    if(ms==3000){return -4;}
    #check(ms==2000);
    return 0;
}
i64 one(i64 key,slice_mut<u8> bytes){return linux_read(key,view_mut(bytes,0,1));}
i64 forbidden(i64 peer,i64 until,i64 timer){#check(false);return -5;}
i64 no_step(i64 peer){#check(false);return -5;}
void packets(){
    i64 sender=linux_datagram();
    i64 receiver=linux_datagram();
    #check(sender>0 && receiver>0);
    auto io=net.Datagrams{clock:tick,wait:linux_wait,send:linux_send,receive:linux_recv};
    u8[1] b=[42];
    #check(net.send_packet(io,sender,receiver,view(b,0,1),net.deadline_with(tick,2000,0))==-110);
    #check(linux_wait(receiver,0,0,0)==-11);
    #check(linux_send(sender,receiver,view(b,0,1))==1 && linux_wait(receiver,0,0,2000)==0);
    b[0]=99;
    #check(net.receive_packet(io,receiver,sender,view_mut(b,0,1),net.deadline_with(tick,2000,0))==-110);
    #check(b[0]==99 && linux_recv(receiver,sender,view_mut(b,0,1))==1 && b[0]==42);
    #check(linux_close(receiver)==0 && linux_close(sender)==0);
}
i32 main(){
    i64 listener=linux_listen();
    i64 client=linux_connect(listener);
    #check(listener>0 && client>0 && linux_wait(client,0,1,2000)==0 && linux_connected(client)==0);
    #check(linux_wait(listener,0,0,2000)==0);
    auto server=net.Server{clock:tick,wait:linux_wait,accept:linux_accept,close:linux_close,handle:forbidden};
    auto late=net.serve(server,listener,1,net.deadline_with(tick,2000,0));
    #check(late.count==0 && late.error==-110);
    i64 peer=linux_accept(listener);
    #check(peer>0 && linux_paired(client,peer)==0 && linux_close(listener)==0);
    auto io=net.Driver{clock:tick,wait:linux_wait,read:one,write:linux_write};
    #check(net.ready_with(tick,stop,client,net.deadline_with(tick,2000,0),1)==-125);
    #check(net.ready_with(tick,interrupt,client,net.deadline_with(tick,4000,0),1)==0);
    #check(net.ready_with(reverse,linux_wait,client,net.deadline_with(reverse,2000,0),1)==-22);
    // Only the first clock call can consume the one-shot file grant.
    #check(net.ready_with(file_clock,linux_wait,client,net.Budget{until:2007,timer:0},1)==-13);
    u8[2] payload=[41,42];
    u8[2] dest=[98,99];
    auto sent=net.write_all(io,client,view(payload,0,2),1,net.deadline(io,4000,0));
    #check(sent.count==1 && sent.error==-110 && !sent.eof);
    #check(linux_wait(peer,0,0,2000)==0 && linux_read(peer,view_mut(dest,0,2))==1);
    #check(dest[0]==41 && dest[1]==99 && linux_wait(peer,0,0,0)==-11);
    // Read a prefix, time out on the ready suffix, and resume.
    #check(linux_write(peer,view(payload,0,2))==2 && linux_wait(client,0,0,2000)==0);
    dest[0]=98;
    auto got=net.read_exact(io,client,view_mut(dest,0,2),net.deadline(io,4000,0));
    #check(got.count==1 && got.error==-110 && !got.eof && dest[0]==41 && dest[1]==99);
    #check(linux_read(client,view_mut(dest,1,2))==1 && dest[1]==42);
    // A TLS driver's zero-time cancellation poll can return either
    // readiness or EAGAIN. Neither may start a late provider operation.
    i64 timer=linux_timer(60000);
    #check(timer>0);
    auto control=net.TlsControl{clock:tick,wait:linux_wait,step:no_step};
    #check(net.tls_complete(control,client,net.deadline(io,2000,timer))==-110);
    #check(linux_write(peer,view(payload,0,1))==1 && linux_wait(client,0,0,2000)==0);
    #check(net.tls_complete(control,client,net.deadline(io,2000,timer))==-110);
    #check(linux_read(client,view_mut(dest,0,1))==1 && dest[0]==41);
    #check(linux_close(timer)==0 && linux_close(peer)==0 && linux_close(client)==0);
    packets();
    return 0;
}
"""


# Keep two clients queued before entering the borrowed-listener loop.
# Do not send a response until the handler has received a complete byte.
SERVER = b"module server;\nimport std.net;\n" + declarations(APP) + b"""
net.Driver driver() {
    return net.Driver{clock:linux_clock,wait:linux_wait,read:linux_read,write:linux_write};
}
i64 echo(i64 peer,i64 until,i64 timer) {
    auto budget=net.Budget{until:until,timer:timer};
    u8[1] b=[0];
    auto got=net.read_exact(driver(),peer,view_mut(b,0,1),budget);
    if (got.error!=0) { return got.error; }
    if (got.count!=1) { return -32; }
    return net.write_all(driver(),peer,view(b,0,1),1,budget).error;
}
i64 prepare(i64 listener,u8 value,net.Budget budget) {
    i64 key=linux_connect(listener);
    #check(key>0 && net.ready(driver(),key,budget,1)==0 && linux_connected(key)==0);
    u8[1] b=[value];
    #check(net.write_all(driver(),key,view(b,0,1),1,budget).count==1);
    #check(linux_shutdown(key)==0);
    return key;
}
void finish(i64 key,u8 value,net.Budget budget) {
    u8[2] b=[0,77];
    auto got=net.read_exact(driver(),key,view_mut(b,0,2),budget);
    #check(got.error==0 && got.count==1 && got.eof && b[0]==value && b[1]==77);
    #check(linux_close(key)==0);
}
i32 main() {
    i64 listener=linux_listen();
    #check(listener>0);
    auto server=net.Server{clock:linux_clock,wait:linux_wait,accept:linux_accept,
                           close:linux_close,handle:echo};
    auto budget=net.deadline(driver(),5000,0);
    i64 a=prepare(listener,21,budget);
    i64 b=prepare(listener,42,budget);
    auto first=net.serve(server,listener,2,budget);
    #check(first.error==0 && first.count==2);
    finish(a,21,budget);
    finish(b,42,budget);
    // Cancellation on an empty queue does not consume the listener.
    i64 timer=linux_timer(5);
    #check(timer>0);
    auto cancel=net.serve(server,listener,1,net.deadline(driver(),2000,timer));
    #check(cancel.count==0 && cancel.error==-125 && linux_close(timer)==0);
    i64 c=prepare(listener,88,budget);
    i64 d=linux_connect(listener);
    #check(d>0 && net.ready(driver(),d,budget,1)==0 && linux_connected(d)==0);
    #check(linux_shutdown(d)==0);
    auto second=net.serve(server,listener,3,budget);
    #check(second.count==1 && second.error==-32);
    finish(c,88,budget);
    u8[1] empty=[99];
    auto eof=net.read_exact(driver(),d,view_mut(empty,0,1),budget);
    #check(eof.eof && eof.count==0 && empty[0]==99);
    #check(linux_close(d)==0 && linux_close(listener)==0);
    return 0;
}
"""


# Queue two clients at the same address and listening port. A check
# of only the listener endpoint would admit the wrong client.
PAIRED = b"module paired;\n" + declarations(APP) + b"""
i32 main(){
    i64 listener=linux_listen();
    i64 first=linux_connect(listener);
    #check(listener>0 && first>0);
    #check(linux_wait(first,0,1,2000)==0 && linux_connected(first)==0);
    #check(linux_wait(listener,0,0,2000)==0);
    i64 next=linux_connect(listener);
    #check(next>0 && linux_wait(next,0,1,2000)==0 && linux_connected(next)==0);
    i64 a=linux_accept(listener);
    #check(a>0 && linux_wait(listener,0,0,2000)==0);
    i64 b=linux_accept(listener);
    #check(b>0);
    #check(linux_paired(first,b)==-13 && linux_paired(a,next)==-13);
    #check(linux_paired(first,next)==-13 && linux_paired(a,b)==-13);
    #check(linux_paired(first,first)==-13 && linux_paired(listener,b)==-9);
    #check(linux_paired(first,a)==0 && linux_paired(b,next)==0);
    #check(linux_close(b)==0 && linux_paired(next,b)==-9);
    #check(linux_close(a)==0 && linux_paired(first,a)==-9);
    #check(linux_close(next)==0 && linux_close(first)==0 && linux_close(listener)==0);
    return 0;
}
"""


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

# Saturate a real nonblocking socket. The peer deliberately reads nothing.
# A canceled write cannot publish bytes. Closing the peer with unread
# data then generates a reset, not the EOF of an orderly half-close.
PRESSURE = b"module pressure;\nimport std.net;\n" + declarations(APP) + b"""
i32 main(){
    auto io=net.Driver{clock:linux_clock,wait:linux_wait,read:linux_read,write:linux_write};
    i64 listener=linux_listen();
    i64 client=linux_connect(listener);
    #check(listener>0 && client>0 && linux_wait(listener,0,0,2000)==0);
    i64 peer=linux_accept(listener);
    #check(peer>0 && linux_wait(client,0,1,2000)==0 && linux_connected(client)==0);
    u8[512] data=[%s];
    usize writes=0;
    bool blocked=false;
    while (!blocked && writes<131072) {
        i64 n=linux_write(client,view(data,0,512));
        if (n==-11) {
            // ACKs can make the descriptor writable again before poll.
            i64 ready=linux_wait(client,0,1,5);
            #check(ready==0 || ready==-110);
            blocked=ready==-110;
        } else { #check(n>0 && n<=512); }
        writes=writes+1;
    }
    #check(blocked && linux_wait(peer,0,0,2000)==0);
    // Keep the send queue full while the other direction is ready.
    // The token must arrive even if no output byte can be accepted.
    u8[2] token=[7,8];
    #check(linux_write(peer,view(data,0,1))==1 && linux_wait(client,0,0,2000)==0);
    i64 cancel=linux_timer(100);
    #check(cancel>0);
    auto shared=net.deadline(io,2000,cancel);
    usize count=0;
    while (true) {
        auto both=net.duplex(io,client,view(data,0,512),view_mut(token,count,1),512,shared);
        #check(both.received<=1-count && !both.eof);
        count=count+both.received;
        if (both.error==-125) { #check(both.sent<512); break; }
        #check(both.sent==512 && both.error==0);
    }
    #check(count==1 && token[0]==42 && token[1]==8 && linux_close(cancel)==0);
    i64 timer=linux_timer(2);
    #check(timer>0);
    // If a late ACK opens a window, retry under the same deadline.
    // Each attempt is exactly one byte, so cancellation leaves no prefix.
    auto budget=net.deadline(io,2000,timer);
    bool cancelled=false;
    while (!cancelled) {
        auto pending=net.write_all(io,client,view(data,0,1),1,budget);
        if (pending.error==-125) {
            #check(pending.count==0 && !pending.eof);
            cancelled=true;
        } else { #check(pending.error==0 && pending.count==1); }
    }
    #check(linux_close(timer)==0 && linux_close(peer)==0);
    #check(linux_wait(client,0,0,2000)==0);
    auto reset=net.read_exact(io,client,view_mut(data,0,1),net.deadline(io,2000,0));
    #check(reset.error==-104 && reset.count==0 && !reset.eof && data[0]==42);
    #check(linux_write(client,view(data,0,1))==-32);
    #check(linux_close(client)==0 && linux_close(listener)==0);
    #check(linux_close(client)==-9 && linux_close(peer)==-9);
    return 0;
}
""" % (b",".join([b"42"] * 512),)


# Corrupt only the returned address, after a real successful accept4.
# The peer is never published. Both borrowed handles remain usable.
ZERO_PORT = b"module zeroport;\n" + declarations(APP) + b"""
i32 main(){
    i64 listener=linux_listen();
    #check(listener>0);
    i32 attempts=0;
    while(attempts<2){
        i64 client=linux_connect(listener);
        #check(client>0 && linux_wait(listener,0,0,2000)==0);
        #check(linux_accept(listener)==-13);
        #check(linux_close(client)==0);
        attempts=attempts+1;
    }
    #check(linux_close(listener)==0);
    return 0;
}
"""


# Suppress the first response to each socket query. A failed lookup must
# leave the listener usable and a failed probe must leave the stream live.
DIAL_ROLLBACK = b"module dialing;\n" + declarations(APP) + b"""
i32 main(){
    i64 listener=linux_listen();
    #check(listener>0 && linux_connect(listener)==-13);
    i64 client=linux_connect(listener);
    #check(client>0 && linux_wait(listener,0,0,2000)==0);
    i64 peer=linux_accept(listener);
    #check(peer>0 && linux_wait(client,0,1,2000)==0);
    #check(linux_connected(client)==-5);
    #check(linux_connected(client)==-13);
    #check(linux_connected(client)==0 && linux_connected(peer)==0);
    #check(linux_close(peer)==0 && linux_close(client)==0 && linux_close(listener)==0);
    return 0;
}
"""


# An untrusted accepted address is rejected before publication. A full
# table must close the new descriptor without consuming the listener.
STREAM_ROLLBACK = b"module accepted;\n" + declarations(APP) + b"""
i32 main(){
    i64 listener=linux_listen();
    #check(listener>0 && linux_accept(listener)==-13);
    i64 client=linux_connect(listener);
    #check(client>0 && linux_wait(listener,0,0,2000)==0);
    i64[14] timers=[0,0,0,0,0,0,0,0,0,0,0,0,0,0];
    usize count=0;
    while(count<14){
        timers[count]=linux_timer(60000);
        #check(timers[count]>0);
        count=count+1;
    }
    #check(linux_accept(listener)==-24);
    while(count>0){
        count=count-1;
        #check(linux_close(timers[count])==0);
    }
    #check(linux_close(client)==0);
    i64 next=linux_connect(listener);
    #check(next>0 && linux_wait(listener,0,0,2000)==0);
    i64 peer=linux_accept(listener);
    #check(peer>0 && linux_wait(next,0,1,2000)==0 && linux_connected(next)==0);
    u8[2] data=[42,43];
    u8[2] saved=[7,8];
    #check(linux_write(next,view(data,0,2))==1);
    #check(linux_write(next,view(data,1,2))==1);
    #check(linux_wait(peer,0,0,2000)==0);
    #check(linux_read(peer,view_mut(saved,0,2))==-5 && saved[0]==7 && saved[1]==8);
    #check(linux_read(peer,view_mut(saved,0,2))==1 && saved[0]==43 && saved[1]==8);
    #check(linux_close(peer)==0 && linux_close(next)==0 && linux_close(listener)==0);
    return 0;
}
"""


# Set the initial sequence to the final usable key in the test image.
# Each later installation must roll back despite already owning an fd.
EXHAUSTED = b"module exhausted;\n" + declarations(APP) + b"""
i32 main() {
    i64 handle=linux_timer(60000);
    #check(handle==9223372036854775806);
    #check(linux_close(handle)==0 && linux_close(handle)==-9);
    #check(linux_close(9223372036854775807)==-9);
    i32 n=0;
    while (n<48) {
        #check(linux_timer(60000)==-75);
        n=n+1;
    }
    return 0;
}
"""


# Deterministic service policy. Forbidden callbacks trap even if a
# source bug accidentally masks an early result with a cleanup failure.
SERVICE_SCRIPT = b"""module service_test;
import std.net;

i64 tick(){return 7;}
i64 bad_clock(){return -4;}
i64 wait(i64 key,i64 timer,i32 direction,i32 ms){
    #check(key==12 && timer==9 && ms==0);
    return -125;
}
i64 admit(i64 until,i64 timer){#check(until==20); return 12;}
i64 missing(i64 until,i64 timer){return -13;}
i64 no_admit(i64 until,i64 timer){#check(false); return -5;}
i64 zero(i64 until,i64 timer){return 0;}
i64 close(i64 key){#check(key==12); return 0;}
i64 failed_close(i64 key){#check(key==12); return -32;}
i64 refused(i64 key){return -71;}
i64 invalid(i64 key){return 1;}
i64 no_key(i64 key){#check(false); return -5;}
i64 stop(){return 0;}
i64 failed_stop(){return -28;}
i64 bad_stop(){return 1;}
i64 handle(i64 key,i64 until,i64 timer){
    #check(key==12 && until==20 && timer==0);
    return 0;
}
i64 rejected(i64 key,i64 until,i64 timer){return -104;}
i64 positive(i64 key,i64 until,i64 timer){return 1;}
i64 no_handler(i64 key,i64 until,i64 timer){#check(false); return -5;}
void expect(net.Served actual,usize count,i64 error){
    #check(actual.count==count && actual.error==error);
}

i32 main(){
    auto budget=net.deadline_with(tick,13,0);
    auto io=net.Service{clock:tick,wait:wait,next:admit,close:close,stop:stop,handle:handle};
    auto tls=net.TlsStages{handshake:close,finish:close};
    expect(net.serve_peers(io,64,budget),64,0);
    expect(net.serve_tls(io,tls,2,budget),2,0);
    io.stop=failed_stop;
    expect(net.serve_peers(io,2,budget),2,-28);
    expect(net.serve_tls(io,tls,1,budget),1,-28);
    io.stop=bad_stop;
    expect(net.serve_peers(io,1,budget),1,-5);
    io.stop=failed_stop;
    io.close=failed_close;
    expect(net.serve_peers(io,2,budget),0,-32);
    expect(net.serve_tls(io,tls,2,budget),0,-32);
    tls.finish=refused;
    expect(net.serve_tls(io,tls,2,budget),0,-71);
    tls.finish=no_key;
    io.handle=rejected;
    expect(net.serve_tls(io,tls,1,budget),0,-104);
    io.handle=positive;
    expect(net.serve_peers(io,1,budget),0,-5);
    io.handle=no_handler;
    tls.handshake=refused;
    expect(net.serve_tls(io,tls,2,budget),0,-71);
    tls.handshake=invalid;
    expect(net.serve_tls(io,tls,1,budget),0,-5);
    tls.handshake=no_key;
    auto cancelled=net.Budget{until:20,timer:9};
    expect(net.serve_tls(io,tls,2,cancelled),0,-125);
    expect(net.serve_peers(io,1,cancelled),0,-125);
    io.close=no_key;
    expect(net.serve_peers(io,1,net.Budget{until:20,timer:12}),0,-5);
    io.next=missing;
    expect(net.serve_tls(io,tls,2,budget),0,-13);
    io.next=zero;
    expect(net.serve_peers(io,2,budget),0,-5);
    io.next=no_admit;
    expect(net.serve_tls(io,tls,0,budget),0,-28);
    expect(net.serve_peers(io,65,budget),0,-22);
    expect(net.serve_peers(io,1,net.Budget{until:7,timer:0}),0,-110);
    expect(net.serve_peers(io,1,net.Budget{until:60008,timer:0}),0,-22);
    expect(net.serve_tls(io,tls,1,net.Budget{until:-75,timer:0}),0,-75);
    expect(net.serve_tls(io,tls,1,net.Budget{until:20,timer:-1}),0,-9);
    io.clock=bad_clock;
    expect(net.serve_peers(io,1,budget),0,-4);
    return 0;
}
"""


# No socket operations. Exercise the same callback contract in the VM
# and both native levels, including attempts to borrow a duplicate key.
PAIR_SCRIPT = b"""
module pairs;
import std.net;
i64 server(){return 3;}
i64 client(){return 8;}
i64 empty(){return 0;}
i64 denied(){return -13;}
i64 unused(){#check(false);return 0;}
i64 no_close(i64 key){#check(false);return 0;}
i64 no_exchange(i64 a,i64 b){#check(false);return 0;}
i64 verify(i64 a,i64 b){#check(a==8 && b==3);return 0;}
i64 cancel(i64 a,i64 b){return -125;}
i64 invalid(i64 a,i64 b){return 1;}
i64 invalid_close(i64 key){return 1;}
i64 release(i64 key){#check(key==8 || key==3);return 0;}
i64 first(i64 key){if(key==8){return -4;}#check(key==3);return -9;}
i64 last(i64 key){if(key==8){return 0;}#check(key==3);return -9;}
i32 main(){
    auto pair=net.DatagramPair{bind_server:denied,bind_client:unused,close:no_close,exchange:no_exchange};
    #check(net.with_datagrams(pair)==-13);
    pair.bind_server=empty;
    #check(net.with_datagrams(pair)==-5);
    pair.bind_server=server;
    pair.close=first;
    pair.bind_client=denied;
    #check(net.with_datagrams(pair)==-13);
    pair.bind_client=empty;
    #check(net.with_datagrams(pair)==-5);
    pair.bind_client=server;
    #check(net.with_datagrams(pair)==-5);
    pair.bind_client=client;
    pair.exchange=cancel;
    #check(net.with_datagrams(pair)==-125);
    pair.exchange=invalid;
    #check(net.with_datagrams(pair)==-5);
    pair.exchange=verify;
    #check(net.with_datagrams(pair)==-4);
    pair.close=last;
    #check(net.with_datagrams(pair)==-9);
    pair.close=invalid_close;
    #check(net.with_datagrams(pair)==-5);
    pair.close=release;
    #check(net.with_datagrams(pair)==0);
    return 0;
}
"""

# With only one free slot, the second endpoint must fail. The adapter
# discards its unpublished descriptor and std.net closes the first.
PAIR_LIMIT = b"module pressure;\nimport std.net;\n" + declarations(UDP) + b"""
i64 forbidden(i64 a,i64 b){#check(false);return 0;}
i32 main(){
    auto pair=net.DatagramPair{bind_server:linux_datagram,bind_client:linux_datagram,
                               close:linux_close,exchange:forbidden};
    i64[15] timers=[0,0,0,0,0,0,0,0,0,0,0,0,0,0,0];
    usize n=0;
    while(n<15){
        timers[n]=linux_timer(60000);
        #check(timers[n]>0);
        n=n+1;
    }
    i32 round=0;
    while(round<48){
        #check(net.with_datagrams(pair)==-24);
        i64 spare=linux_datagram();
        #check(spare>0 && linux_close(spare)==0);
        round=round+1;
    }
    while(n>0){
        n=n-1;
        #check(linux_close(timers[n])==0);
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
    #check(linux_send(other,server,view(payload,0,3))==3);
    #check(linux_send(peer,server,view(payload,0,3))==3);
    #check(linux_send(peer,server,view(payload,1,2))==1);
    #check(linux_close(other)==0 && linux_close(other)==-9);
    i64 replacement=linux_datagram();
    #check(replacement>other);
    #check(linux_recv(server,other,view_mut(buffer,0,3))==-9);
    #check(linux_send(peer,other,view(payload,0,3))==-9);
    // A sender mismatch wins even when the message is also too long.
    #check(linux_recv(server,peer,view_mut(buffer,0,2))==-13);
    #check(buffer[0]==7 && buffer[1]==8 && buffer[2]==9);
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

# Fail or suppress the first receive or its peer lookup. The real
# datagram must remain queued until the next complete operation.
MISSING_ADDRESS = b"module missing;\n" + declarations(UDP) + b"""
i32 main() {
    i64 server=linux_datagram();
    i64 peer=linux_datagram();
    u8[1] payload=[42];
    u8[2] saved=[7,8];
    #check(linux_send(peer,server,view(payload,0,1))==1);
    #check(linux_recv(server,peer,view_mut(saved,0,2))==-13);
    #check(saved[0]==7 && saved[1]==8);
    #check(linux_recv(server,peer,view_mut(saved,0,2))==1);
    #check(saved[0]==42 && saved[1]==8);
    #check(linux_close(server)==0 && linux_close(peer)==0);
    return 0;
}
"""


def ipv6(source):
    # Replace both direct calls and thin callbacks supplied to std.net.
    return re.sub(rb"\b(linux_datagram|linux_listen)\b", rb"\g<1>6", source)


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
SCRIPTED = (NETWORK.parent / "partial.c100").read_bytes()


READ = b"""module app;
#extern_c i64 linux_read(i64 key, slice_mut<u8> data);
i32 main() {
    u8[1] a=[1];
"""


def refusals(stream):
    for signature in (
        "i64 linux_peer(i64 a,u64 b)", "i64 linux_peer(i32 a,i64 b)", "i64 linux_peer(i64 a)",
        "i64 linux_open()", "i64 linux_listenX()", "i64 xinux_listen()",
        "u64 linux_listen()", "i64 linux_listen(i32 port)",
        "i64 linux_paired(i64 key)", "i64 linux_paired(i64 a,u64 b)",
        "i64 linux_paired(u64 a,i64 b)", "u64 linux_paired(i64 a,i64 b)",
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
    assert project(stream, "--project", APP, status=1).startswith(b"E0700")


def limit_descriptors():
    resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))


def run(*args, status=0):
    p = subprocess.run(args, capture_output=True, timeout=10, env={"PATH": ""},
                       preexec_fn=limit_descriptors)
    assert p.returncode == status and not p.stdout, (args, p.returncode, p.stderr[:500])
    if not status:
        assert not p.stderr, p.stderr


def udp_example():
    text = (ROOT/"docs/seed-platform.md").read_bytes()
    section = text.split(b"## One connected UDP peer", 1)[1]
    return section.split(b"```c100\n", 1)[1].split(b"```", 1)[0]


def udp_exchange(args, family=socket.AF_INET, *, messages=((b"ping", b"PING"),),
                 wrong=False, status=0, **options):
    """Accept only a loopback source. Keep the chosen port reserved until exit."""
    host = "127.0.0.2" if family == socket.AF_INET else "::1"
    with socket.socket(family, socket.SOCK_DGRAM) as server:
        server.bind((host, 0))
        server.settimeout(30 if "cwd" in options else 5)
        pin = ("4:" if family == socket.AF_INET else "6:")+socket.inet_pton(family, host).hex()
        pin += ":"+str(server.getsockname()[1])
        launch = [pin if arg == "PIN" else arg for arg in args]
        with subprocess.Popen(launch, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options) as proc:
            try:
                client = None
                for expected, response in messages:
                    data, source = server.recvfrom(64)
                    assert data == expected and source[0] in ("127.0.0.1", "127.0.0.2", "::1")
                    assert client in (None, source)
                    client = source
                    if wrong:
                        with socket.socket(family, socket.SOCK_DGRAM) as rogue:
                            rogue.bind((host, 0))
                            rogue.sendto(b"BAD!", source)
                    if response is not None:
                        server.sendto(response, source)
                out, err = proc.communicate(timeout=5)
                assert proc.returncode == status and not out, (launch, status, proc.returncode, out, err[:500])
            finally:
                if proc.poll() is None:
                    proc.kill()
        server.setblocking(False)
        try:
            extra = server.recv(64)
        except BlockingIOError:
            return pin
        raise AssertionError(extra)


def udp_grants(stream, build, audit=False):
    flag = "--udp-peer"
    signature = b"linux_udp_peer(i64 until,i64 timer)"
    empty = b"module pin; #extern_c i64 "+signature+b"; i32 main(){return 0;}"
    for bad in (empty.replace(b"i64 timer", b"u64 timer"), empty.replace(b",i64 timer", b""),
                empty.replace(b"i64 linux", b"i32 linux")):
        assert command([stream, MODE], bad, status=1).startswith(b"E0400")
    for other in (b"linux_peer(i64 until,i64 timer)", b"linux_incoming(i64 until,i64 timer)",
                  b"linux_query(i64 until,i64 timer,slice_mut<u8> wire)"):
        extra = b"#extern_c i64 "+other+b";"
        for mixed in (empty.replace(b"module pin;", b"module pin;"+extra), empty+extra):
            assert command([stream, MODE], mixed, status=1).startswith(b"E0400")
    assert command([stream, MODE+"-tls"], empty, status=1).startswith(b"E0400")
    assert command([stream, "--modules"], empty, status=1).startswith(b"E0700")
    plain = command([stream, MODE], empty.replace(signature, b"linux_datagram()"))
    assert b"@udpio" not in plain and b"--udp-peer" not in plain
    pin = "4:7f000002:9000"
    run(build("udp-plain", plain), flag, pin, status=2)
    # Nonlocal addresses only reach a parser with no socket calls.
    parser = build("udp-args", command([stream, MODE], empty))
    for valid in ("4:c0000201:1", "6:20010db8"+"0"*23+"1:65535"):
        run(parser, flag, valid)
    for value in ("", "--input-file", "4:7F000002:1", "4:00000000:1", "4:e0000001:1", "4:7f000002:0",
                  "4:7f000002:01", "6:"+"0"*32+":1", "6:ff00"+"0"*28+":1", "6:fe80"+"0"*28+":1"):
        run(parser, flag, value, status=2)
    for extra in ((flag, pin), ("--tcp-peer", pin), ("--tcp-listen", pin),
                  ("--input-file", "ignored"), ("--dns-query", pin, "node.test", "A")):
        run(parser, flag, pin, *extra, status=2)
        run(parser, *extra, flag, pin, status=2)
    run(parser, flag, status=2)
    run(parser, "--tcp-peer", pin, status=2)

    def build_app(label, source):
        module = project(stream, MODE+"-project", source)
        assert b"--udp-peer" in module and b"--tcp-peer" not in module
        return build("udp-"+label, module)

    src = udp_example().replace(b"if (outcome==0)", b"""
    #check(linux_udp_peer(budget.until,0)==-13);
    if (outcome==-90) { return 4; }
    if (outcome==-125) { return 5; }
    if (outcome==-110) { return 6; }
    if (outcome==-5) { return 7; }
    if (outcome==0)""").replace(b"if (got<0) { return got; }", b"""if (got<0) {
        #check(reply[0]==0 && reply[1]==0 && reply[2]==0 && reply[3]==0);
        return got;
    }""")
    app = build_app("connected", src)
    run(app, status=3)
    log = app.parent/"peer-udp.trace"
    trace = [shutil.which("strace"), "-qq", "-o", log, "-e", "trace=network,poll,close"] if audit else []

    def exchange(exe=app, family=socket.AF_INET, fault=None, **kwargs):
        inject = ["-e", "inject="+fault] if fault else []
        udp_exchange([*trace, *inject, exe, flag, "PIN"], family, env={"PATH": ""}, **kwargs)
        if audit:
            calls = log.read_text()
            assert not fault or "(INJECTED)" in calls, calls
            fd, = re.findall(r"^socket\(.*SOCK_DGRAM\|SOCK_CLOEXEC\|SOCK_NONBLOCK.*\) += (\d+)$", calls, re.M)
            assert calls.count("connect(") == calls.count("getpeername(") == calls.count("close("+fd+")") == 1
            assert "SO_ERROR" in calls and "bind(" not in calls, calls
            if family == socket.AF_INET6:
                assert "IPV6_V6ONLY, [1], 4) = 0" in calls
            for match in re.finditer(r"^sendto\(.*$", calls, re.M):
                assert ", NULL, 0)" in match[0] and match.start() > calls.index("getpeername("), calls

    # The client has only this one connected key. Empty packets and
    # one further exchange must use the same source address and port.
    repeat = src.replace(b"    i64 sent=", b"""
    #check(net.send_packet(io,key,0,view(request,0,0),budget)==0);
    #check(net.receive_packet(io,key,0,view_mut(reply,0,0),budget)==0);
    i64 sent=""")
    again = build_app("empty", repeat)
    for family in (socket.AF_INET, socket.AF_INET6):
        exchange(family=family, wrong=True)
        exchange(again, family, messages=((b"", b""), (b"ping", b"PING")))
        exchange(family=family, messages=((b"ping", b"PING!"),), status=4)
    # Corrupt the returned port or scope after a real receive. The
    # handler checks that the staged payload never reached its caller.
    module = project(stream, MODE+"-project", src)
    anchor = b"  ret i64 %readn\n"
    assert module.count(anchor) == 1
    for family, offset in ((socket.AF_INET, 2), (socket.AF_INET6, 24)):
        corrupt = (f"  %field = getelementptr i8, ptr %source, i64 {offset}\n"
                   "  %value = load i8, ptr %field\n"
                   "  %other = xor i8 %value, 1\n"
                   "  store i8 %other, ptr %field\n").encode()
        altered = build("udp-reported"+str(offset), module.replace(anchor, corrupt+anchor))
        exchange(altered, family, status=3)
    timeout = build_app("timeout", src.replace(b"linux_clock,2000,0", b"linux_clock,250,0"))
    exchange(timeout, messages=((b"ping", None),), status=6)
    cancel = src.replace(b"i32 main()", b"#extern_c i64 linux_timer(i32 ms); i32 main()")
    cancel = cancel.replace(b"auto budget=net.deadline_with(linux_clock,2000,0);",
                            b"i64 t=linux_timer(250); #check(t>0); auto budget=net.deadline_with(linux_clock,2000,t);")
    cancel = cancel.replace(b"if (outcome==-125)", b"#check(linux_close(t)==0); if (outcome==-125)")
    exchange(build_app("cancel", cancel), messages=((b"ping", None),), status=5)

    # Raw operations cannot redirect via loopback keys, use the connected
    # key for streams or recover its authority through a recycled slot.
    probe = b"""module probe;
#extern_c i64 linux_clock();
#extern_c i64 linux_timer(i32 ms);
#extern_c i64 linux_close(i64 key);
#extern_c i64 linux_udp_peer(i64 until,i64 timer);
#extern_c i64 linux_datagram();
#extern_c i64 linux_send(i64 local,i64 peer,slice<u8> bytes);
#extern_c i64 linux_recv(i64 local,i64 peer,slice_mut<u8> bytes);
#extern_c i64 linux_write(i64 key,slice<u8> bytes);
#extern_c i64 linux_shutdown(i64 key);
i32 main() {
    i64 now=linux_clock();
    TEST
    #check(linux_udp_peer(now+2000,0)==-13);
    return 0;
}"""
    failures = (b"#check(linux_udp_peer(now,0)==-110);", b"#check(linux_udp_peer(now+120000,0)==-22);",
                b"#check(linux_udp_peer(now+2000,42)==-9);",
                b"i64 t=linux_timer(1); while(linux_clock()<now+20){}"
                b"#check(linux_udp_peer(now+2000,t)==-125); #check(linux_close(t)==0);")
    for i, test in enumerate(failures):
        check = build("udp-fail"+str(i), command([stream, MODE], probe.replace(b"TEST", test)))
        run(*trace, check, flag, pin)
        if audit:
            assert "socket(" not in log.read_text()
    full = b"""
    i64[16] ids=[0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0];
    usize i=0;
    while (i<16) { ids[i]=linux_timer(60000); #check(ids[i]>0); i=i+1; }
    #check(linux_udp_peer(now+2000,0)==-24);
    while (i>0) { i=i-1; #check(linux_close(ids[i])==0); }"""
    check = build("udp-full", command([stream, MODE], probe.replace(b"TEST", full)))
    run(*trace, check, flag, pin)
    if audit:
        calls = log.read_text()
        assert "sendto(" not in calls and calls.count("close(") == 17, calls
    mix = b"""
    i64 key=linux_udp_peer(now+2000,0);
    #check(key>0 && linux_udp_peer(now+2000,0)==-13);
    i64 a=linux_datagram();
    i64 b=linux_datagram();
    #check(a>0 && b>0);
    u8[1] data=[42];
    u8[1] buf=[77];
    #check(linux_send(key,key,view(data,0,1))==-9);
    #check(linux_send(key,a,view(data,0,1))==-9 && linux_send(b,key,view(data,0,1))==-9);
    #check(linux_send(a,0,view(data,0,1))==-9 && linux_recv(b,0,view_mut(buf,0,1))==-9);
    #check(linux_write(key,view(data,0,1))==-9 && linux_shutdown(key)==-9);
    #check(linux_recv(key,0,view_mut(buf,0,1))==-11 && buf[0]==77);
    #check(linux_send(a,b,view(data,0,1))==1);
    #check(linux_recv(b,key,view_mut(buf,0,1))==-9 && buf[0]==77);
    #check(linux_recv(key,a,view_mut(buf,0,1))==-9 && buf[0]==77);
    #check(linux_recv(b,a,view_mut(buf,0,1))==1 && buf[0]==42);
    #check(linux_close(key)==0 && linux_close(key)==-9);
    i64 next=linux_datagram();
    #check(next>key && linux_send(key,0,view(data,0,1))==-9);
    #check(linux_send(next,0,view(data,0,1))==-9);
    #check(linux_close(next)==0 && linux_close(a)==0 && linux_close(b)==0);"""
    check = build("udp-mix", command([stream, MODE], probe.replace(b"TEST", mix)))
    run(*trace, check, flag, pin)
    if audit:
        calls = log.read_text()
        assert calls.count("sendto(") == 1 and calls.count("recvfrom(") == 2, calls
        exchange(fault="recvfrom:error=EINTR:when=1")
        exchange(fault="close:error=EIO:when=1", status=7)
        # A missing source must not authorize the received prefix.
        exchange(fault="recvfrom:retval=4:when=1", status=3)
        for fault, status in (("getpeername:retval=0", 3), ("sendto:retval=3", 7)):
            run(*trace, "-e", "inject="+fault+":when=1", app, flag, pin, status=status)
            calls = log.read_text()
            assert "(INJECTED)" in calls and calls.count("close(") == 1 and "recvfrom(" not in calls, calls
            assert calls.count("sendto(") == int(status == 7), calls


def dns_example():
    text = (ROOT / "docs/seed-platform.md").read_bytes()
    section = text.split(b"## One explicit DNS query", 1)[1]
    return section.split(b"```c100\n", 1)[1].split(b"```", 1)[0]


def dns_exchange(args, family=socket.AF_INET, record="A", *, reply=lambda x: x, wrong=False,
                 status=0, **options):
    """Run against one bound loopback resolver. Never use an external nameserver."""
    import struct
    host = "127.0.0.2" if family == socket.AF_INET else "::1"
    kind, address = (1, b"\x7f\0\0\1") if record == "A" else (28, b"\0"*15 + b"\1")
    with socket.socket(family, socket.SOCK_DGRAM) as resolver:
        resolver.bind((host, 0))
        resolver.settimeout(30 if "cwd" in options else 5)
        pin = ("4:" if family == socket.AF_INET else "6:") + socket.inet_pton(family, host).hex()
        pin += ":" + str(resolver.getsockname()[1])
        grant = ["--dns-query", pin, "node.test", record]
        launch = [item for arg in args for item in (grant if arg == "QUERY" else [arg])]
        with subprocess.Popen(launch, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options) as proc:
            try:
                data, src = resolver.recvfrom(300)
                assert src[0] in ("127.0.0.1", "127.0.0.2", "::1"), src
                assert data[2:] == b"\1\0\0\1"+b"\0"*6+b"\x04node\x04test\0"+struct.pack("!HH", kind, 1)
                packet = data[:2]+b"\x81\x80\0\1\0\1"+data[8:]+b"\xc0\x0c"+data[-4:]
                packet += struct.pack("!IH", 60, len(address))+address
                if wrong:
                    with socket.socket(family, socket.SOCK_DGRAM) as rogue:
                        rogue.bind((host, 0))
                        rogue.sendto(packet, src)
                elif reply:
                    resolver.sendto(reply(packet), src)
                out, err = proc.communicate(timeout=5)
                assert proc.returncode == status and not out, (launch, proc.returncode, out, err[:500])
            finally:
                if proc.poll() is None:
                    proc.kill()
        resolver.setblocking(False)
        try:
            duplicate = resolver.recv(300)
        except BlockingIOError:
            return pin
        raise AssertionError(duplicate)


def resolver_grants(stream, build, audit=False):
    signature = b"linux_query(i64 until,i64 timer,slice_mut<u8> wire)"
    empty = b"module query; #extern_c i64 "+signature+b"; i32 main(){return 0;}"
    for wrong in (empty.replace(b"slice_mut", b"slice"), empty.replace(b"u8>", b"i32>"),
                  empty.replace(b"i64 timer", b"u64 timer"), empty.replace(b",slice_mut<u8> wire", b"")):
        assert command([stream, MODE], wrong, status=1).startswith(b"E0400")
    for name in (b"linux_incoming", b"linux_peer"):
        extra = b"#extern_c i64 "+name+b"(i64 until,i64 timer);"
        for mixed in (empty.replace(b"module query;", b"module query;" + extra), empty + extra):
            assert command([stream, MODE], mixed, status=1).startswith(b"E0400")
    assert command([stream, MODE+"-tls"], empty, status=1).startswith(b"E0400")
    assert command([stream, "--modules"], empty, status=1).startswith(b"E0700")
    plain = command([stream, MODE], empty.replace(signature, b"linux_clock()"))
    assert b"@dnsup" not in plain and b"--dns-query" not in plain
    flag, pin, name = "--dns-query", "4:7f000002:5300", "node.test"
    grant = [flag, pin, name, "A"]
    run(build("no-resolver", plain), *grant, status=2)
    source = dns_example().replace(b"if (got==-13)", b"""
    #check(linux_query(now+2000,0,view_mut(wire,0,55))==-13);
    usize i=0;
    if (got>0 && got<=55) { i=cast<usize>(got); }
    while (i<55) { #check(wire[i]==request[i]); i=i+1; }
    if (got==-74) { return 5; }
    if (got==-90) { return 6; }
    if (got==-125) { return 7; }
    if (got==-110) { return 8; }
    if (got==-9) { return 9; }
    if (got==-22) { return 10; }
    if (got==-5) { return 11; }
    if (got==-13)""")

    def compile_query(label, program):
        ir = project(stream, MODE+"-project", program)
        assert b"--dns-query" in ir and b"--tcp-peer" not in ir and b"--tcp-listen" not in ir
        return build(label, ir)

    app = compile_query("query", source)
    app6 = compile_query("query6", source.replace(b"dns.query(", b"dns.query6(")
                         .replace(b".resolver_answer(", b".resolver_answer6(")
                         .replace(b"answer.address==2130706433", b"answer.address[0]==0 && answer.address[15]==1"))
    run(app, status=3)
    run(app, flag, pin, "mode.test", "A", status=3)
    run(app, flag, pin, name, "AAAA", status=3)
    for host in ("", "-opt", "node-", "Node.test", "node.", ".node", "n..test", "127.0.0.1",
                 "a"*64+".test", ("a"*63+".")*3+"b"*62):
        run(app, flag, pin, host, "A", status=2)
    for kind in ("", "a", "AA", "AAA", "AAAAA", "CNAME", "--tls"):
        run(app, flag, pin, name, kind, status=2)
    for invalid in ("4:00000000:1", "4:7f000002:0", "4:e0000001:1", "6:"+"0"*32+":1"):
        run(app, flag, invalid, name, "A", status=2)
    for args in (grant[:1], grant[:2], grant[:3], grant+grant, grant+["--tcp-peer", pin],
                 grant+["--tcp-listen", pin], grant+["--input-file", "ignored"]):
        run(app, *args, status=2)

    log = app.parent/"resolver.trace"
    trace = [shutil.which("strace"), "-qq", "-o", log, "-e", "trace=network,poll,close,getrandom"] if audit else []

    def exchange(exe=app, family=socket.AF_INET, record="A", fault=None, **kwargs):
        inject = ["-e", "inject="+fault] if fault else []
        dns_exchange([*trace, *inject, exe, "QUERY"], family, record, env={"PATH": ""}, **kwargs)
        if audit:
            calls = log.read_text()
            assert not fault or "(INJECTED)" in calls, calls
            assert calls.count("getrandom(") == calls.count("sendto(") == 1, calls
            assert "2, GRND_NONBLOCK) = 2" in calls, calls
            assert "connect(" not in calls and "bind(" not in calls, calls
            fd, = re.findall(r"^socket\(.*SOCK_DGRAM\|SOCK_CLOEXEC\|SOCK_NONBLOCK.*\) += (\d+)$", calls, re.M)
            assert calls.count("close("+fd+")") == 1, calls
            if family == socket.AF_INET6:
                assert calls.count("IPV6_V6ONLY, [1], 4) = 0") == 1

    for family in (socket.AF_INET, socket.AF_INET6):
        exchange(family=family)
        exchange(app6, family, "AAAA")
        exchange(family=family, wrong=True, status=3)
    exchange(reply=lambda data: data[:2]+b"\x85\0"+data[4:])
    exchange(reply=lambda data: data[:3]+b"\x83\0\1\0\0"+data[8:27], status=4)
    for index in (0, 1, 2, 3, 4, 7, 9, 11, 13, 24, 27, 28, 30, 32, 33, 38):
        def corrupt(data):
            mask = 128 if index in (3, 33) else 2
            return data[:index]+bytes([data[index]^mask])+data[index+1:]
        exchange(reply=corrupt, status=5)
    for mutate in (lambda p: b"", lambda p: p[:26], lambda p: p[:-1], lambda p: p+b"x"):
        exchange(reply=mutate, status=5)
    exchange(app6, record="AAAA", reply=lambda p: p+b"x", status=6)

    for index, (args, status) in enumerate(((b"now,0", 8), (b"now+120000,0", 10), (b"now+2000,42", 9),
                                           (b"now+2000,0", 6), (b"now+250,0", 8))):
        program = source.replace(b"now+2000,0", args, 1)
        if status == 6:
            program = program.replace(b"linux_query(now+2000,0,view_mut(wire,0,55))",
                                      b"linux_query(now+2000,0,view_mut(wire,0,54))", 1)
        probe = compile_query("query-limit"+str(index), program)
        if index == 4:
            exchange(probe, reply=None, status=status)
        else:
            run(*trace, probe, *grant, status=status)
            if audit:
                assert "socket(" not in log.read_text()
    timer = source.replace(b"i32 main()", b"#extern_c i64 linux_timer(i32 delay);"
                           b"#extern_c i64 linux_close(i64 key); i32 main()")
    timer = timer.replace(b"i64 got=linux_query(now+2000,0", b"i64 key=linux_timer(250);"
                          b"#check(key>0); i64 got=linux_query(now+2000,key")
    timer = timer.replace(b"if (got==-125)", b"#check(linux_close(key)==0); if (got==-125)")
    exchange(compile_query("query-cancel", timer), reply=None, status=7)
    expired = timer.replace(b"linux_timer(250);", b"linux_timer(1); while(linux_clock()<now+20){}")
    forged = source.replace(b"auto request=wire;", b"wire[0]=1; auto request=wire;")
    for label, program, expected in (("expired", expired, 7), ("forged", forged, 3)):
        run(*trace, compile_query("query-"+label, program), *grant, status=expected)
        if audit:
            assert "socket(" not in log.read_text() and "getrandom(" not in log.read_text()
    if audit:
        exchange(fault="recvfrom:error=EINTR:when=1")
        exchange(fault="close:error=EIO:when=1", status=11)
        run(*trace, "-e", "inject=getrandom:retval=1:when=1", app, *grant, status=11)
        assert "(INJECTED)" in log.read_text() and "socket(" not in log.read_text()


def incoming_example():
    text = (ROOT / "docs/seed-platform.md").read_bytes()
    section = text.split(b"### One inbound TCP connection", 1)[1]
    return section.split(b"```c100\n", 1)[1].split(b"```", 1)[0]


def local_pin(family, host):
    assert (family, host) in ((socket.AF_INET, "127.0.0.2"), (socket.AF_INET6, "::1"))
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        probe.bind((host, 0))
        port = probe.getsockname()[1]
    return ("4:" if family == socket.AF_INET else "6:") + socket.inet_pton(family, host).hex() + ":" + str(port)


def incoming_exchange(args, host, pin, *, status=0, audit=None, accepted=1, replies=None, **options):
    import time

    family = socket.AF_INET if host == "127.0.0.2" else socket.AF_INET6
    assert host in ("127.0.0.2", "::1")
    port = int(pin.rsplit(":", 1)[1])
    end = time.monotonic() + 30
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options) as proc:
        try:
            if replies is None:
                replies = 0 if status else accepted
            for attempt in range(accepted):
                while time.monotonic() < end and proc.poll() is None:
                    with socket.socket(family, socket.SOCK_STREAM) as conn:
                        conn.settimeout(5)
                        try:
                            conn.connect((host, port))
                        except ConnectionRefusedError:
                            time.sleep(0.01)
                            continue
                        if attempt>=replies:
                            assert conn.recv(1) == b""
                        else:
                            conn.sendall(b"pi")
                            if audit:
                                # Wait for the first successful short read.
                                first = time.monotonic() + 3
                                while audit.read_text().count('"pi", 4)')<=attempt:
                                    assert time.monotonic() < first, audit.read_text()
                                    time.sleep(0.005)
                            conn.sendall(b"ng")
                            conn.shutdown(socket.SHUT_WR)
                            with conn.makefile("rb") as reply:
                                assert reply.read(5) == b"PING"
                        break
                else:
                    raise AssertionError((args, proc.poll(), proc.communicate() if proc.poll() is not None else "timeout"))
            data = proc.communicate(timeout=10)
            if status==101:
                assert proc.returncode==status and not data[0] and data[1].startswith(b"T"), data
            else:
                assert proc.returncode == status and data == (b"", b""), (args, proc.returncode, data)
        finally:
            if proc.poll() is None:
                proc.kill()
    # The process is finished. No listening descriptor survives return.
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        probe.settimeout(2)
        assert probe.connect_ex((host, port)) != 0


def batch_example():
    text = (ROOT/"docs/seed-platform.md").read_bytes()
    section = text.split(b"### Bounded plaintext TCP listener", 1)[1]
    return section.split(b"```c100\n", 1)[1].split(b"```", 1)[0]


def batch_grants(stream, build, audit=False):
    flag = "--tcp-serve"
    pin = "4:7f000002:9000"
    pair = b"linux_next(i64 until,i64 timer); #extern_c i64 linux_stop()"
    empty = b"module service; #extern_c i64 "+pair+b"; i32 main(){return 0;}"
    for bad in (empty.replace(b"i64 timer", b"u64 timer"), empty.replace(b",i64 timer", b""),
                empty.replace(b"linux_stop()", b"linux_stop(i64 count)")):
        assert command([stream, MODE], bad, status=1).startswith(b"E0400")
    for other in (b"linux_peer(i64 until,i64 timer)", b"linux_incoming(i64 until,i64 timer)",
                  b"linux_udp_peer(i64 until,i64 timer)", b"linux_query(i64 until,i64 timer,slice_mut<u8> data)"):
        extra = b"#extern_c i64 "+other+b";"
        for bad in (empty.replace(b"module service;", b"module service;"+extra), empty+extra):
            assert command([stream, MODE], bad, status=1).startswith(b"E0400")
    assert command([stream, MODE+"-tls"], empty, status=1).startswith(b"E0400")
    assert command([stream, "--modules"], empty, status=1).startswith(b"E0700")
    single = command([stream, MODE], empty.replace(pair, b"linux_incoming(i64 until,i64 timer)"))
    assert b"@quota" not in single and b"--tcp-serve" not in single
    run(build("batch-single", single), flag, pin, "2", status=2)
    parser = build("batch-args", command([stream, MODE], empty))
    for n in ("1", "2", "10", "64"):
        run(parser, flag, pin, n)
    for n in ("", "0", "00", "01", "-1", "+2", "2 ", "65", "99", "100", "--opt"):
        run(parser, flag, pin, n, status=2)
    for bad in ("4:00000000:1", "4:e0000001:1", "4:7f000002:0", "6:"+"0"*32+":1", "6:fe80"+"0"*28+":1"):
        run(parser, flag, bad, "2", status=2)
    for args in ((flag,), (flag, pin), ("--tcp-listen", pin), ("--tcp-listen", pin, "2"),
                 (flag, pin, "2", "--tcp-peer", pin), (flag, pin, "2", "--input-file", "ignored"),
                 (flag, pin, "2", flag, pin, "2")):
        run(parser, *args, status=2)

    def program(label, text):
        ir = project(stream, MODE+"-project", text)
        assert b"--tcp-serve" in ir and b"--tcp-listen" not in ir
        return build("batch-"+label, ir)

    acquire = b"    if (outcome==0) { outcome=net.with_peer(server,budget); }"
    # Keep the low-level API under direct test for retries and misuse.
    manual = batch_example().split(b"i32 main()", 1)[0]+b"""i32 main() {
    auto server=net.Client{clock:linux_clock,wait:linux_wait,dial:linux_next,
                           close:linux_close,handle:respond};
    auto budget=net.deadline_with(linux_clock,5000,0);
    i64 outcome=net.with_peer(server,budget);
    if (outcome==0) { outcome=net.with_peer(server,budget); }
    i64 stopped=linux_stop();
    if (outcome==0 && stopped==0) { return 0; }
    if (outcome==-13) { return 3; }
    return 1;
}
"""
    text = manual.replace(b"    i64 stopped=linux_stop();", b"""
    if (outcome!=0) { #check(linux_next(budget.until,0)==-13); }
    i64 stopped=linux_stop();
    #check(linux_stop()==0 && linux_next(budget.until,0)==-13);
    if (outcome==-125) { return 5; }
    if (outcome==-110) { return 6; }
    if (outcome==-5) { return 7; }
    if (outcome==-24) { return 8; }
    if (outcome==-22) { return 9; }
    if (outcome==-16) { return 10; }
    if (outcome==-9) { return 11; }""")
    app = program("serve", text)
    run(app, status=3)
    log = app.parent/"batch.trace"
    trace = [shutil.which("strace"), "-qq", "-o", log, "-e", "trace=network,poll,close,read,timerfd_create"] if audit else []

    def exchange(exe=app, *, count=2, accepted=2, replies=None, status=0, family=socket.AF_INET, fault=None):
        host = "127.0.0.2" if family == socket.AF_INET else "::1"
        target = local_pin(family, host)
        inject = ["-e", "inject="+fault] if fault else []
        incoming_exchange([*trace, *inject, exe, flag, target, str(count)], host, target, accepted=accepted,
                          replies=accepted if replies is None else replies, status=status,
                          audit=log if audit and accepted<10 else None, env={"PATH": ""}, preexec_fn=limit_descriptors)
        if audit:
            calls = log.read_text()
            assert not fault or "(INJECTED)" in calls, calls
            assert calls.count("socket(")==calls.count("bind(")==calls.count("listen(")==1, calls
            assert calls.count("accept4(")==accepted and "connect(" not in calls, calls
            fd, = re.findall(r"^socket\(.*SOCK_CLOEXEC\|SOCK_NONBLOCK.*\) += (\d+)$", calls, re.M)
            peers = re.findall(r"^accept4\(.*SOCK_CLOEXEC\|SOCK_NONBLOCK.*\) += (\d+)$", calls, re.M)
            assert calls.count("close("+fd+")")==1 and len(peers)==accepted, calls
            # The full-table case recycles an accepted fd as a cancellation timer.
            timers = re.findall(r"^timerfd_create\(.*\) += (\d+)$", calls, re.M)
            for key in set(peers+timers):
                assert key!=fd and calls.count("close("+key+")")==peers.count(key)+timers.count(key), calls
            if status==0 and count==accepted:
                assert calls.count("getsockname(")==2*accepted
                assert calls.rindex("accept4(")<calls.index("close("+fd+")")<calls.rindex("getsockname(")
            return calls

    managed = batch_example().replace(b"    if (served.error==0", b"""
    #check(linux_next(budget.until,0)==-13);
    if (served.error!=0) { #check(served.count==1); }
    if (served.error==-125) { return 5; }
    if (served.error==-110) { return 6; }
    if (served.error==0""")
    service = program("service", managed)
    for family in (socket.AF_INET, socket.AF_INET6):
        exchange(service, family=family, count=3)
    exchange(service, count=1, accepted=1, status=3)
    expired = managed.replace(b"linux_clock,5000,0", b"linux_clock,650,0")
    exchange(program("service-expiry", expired), accepted=1, status=6)
    armed = managed.replace(b"i32 main()", b"#extern_c i64 linux_timer(i32 ms); i32 main()")
    armed = armed.replace(b"    auto budget=net.deadline_with(linux_clock,5000,0);", b"""
    i64 t=linux_timer(850);
    #check(t>0);
    auto budget=net.deadline_with(linux_clock,5000,t);""")
    armed = armed.replace(b"#check(linux_next(budget.until,0)==-13);",
                          b"#check(linux_next(budget.until,0)==-13 && linux_close(t)==0);")
    exchange(program("service-timer", armed), accepted=1, status=5)
    # Revocation before first use must not create an endpoint.
    revoke = text.replace(b"    i64 outcome=net.with_peer(server,budget);", b"""
    #check(linux_stop()==0);
    i64 outcome=net.with_peer(server,budget);""")
    run(*trace, program("revoke", revoke), flag, pin, "64", status=3)
    if audit:
        assert "socket(" not in log.read_text(), log.read_text()
    for family in (socket.AF_INET, socket.AF_INET6):
        exchange(family=family)
    # Explicit stop closes a partially used grant. A count of one
    # cannot be extended to two, even by a valid second admission call.
    exchange(count=64)
    exchange(count=1, accepted=1, status=3)
    changed = text.replace(acquire, b"    if (outcome==0) { outcome=linux_next(budget.until+1,0); }")
    exchange(program("changed", changed), accepted=1, status=9)
    busy = text.replace(acquire, b"").replace(b"    i64 outcome=net.with_peer(server,budget);", b"""
    i64 key=linux_next(budget.until,0);
    #check(key>0);
    i64 outcome=linux_next(budget.until,0);
    #check(linux_close(key)==0);""")
    exchange(program("busy", busy), accepted=1, replies=0, status=10)
    timeout = text.replace(b"linux_clock,5000,0", b"linux_clock,600,0")
    exchange(program("timeout", timeout), accepted=1, status=6)
    timed = text.replace(b"i32 main()", b"#extern_c i64 linux_timer(i32 ms); i32 main()")
    switched = timed.replace(acquire, b"""
    i64 t=linux_timer(5000);
    #check(t>0);
    outcome=linux_next(budget.until,t);
    #check(linux_close(t)==0);""")
    exchange(program("switched", switched), accepted=1, status=9)
    cancelled = timed.replace(b"auto budget=net.deadline_with(linux_clock,5000,0);", b"""
    i64 t=linux_timer(750);
    #check(t>0);
    auto budget=net.deadline_with(linux_clock,5000,t);""")
    cancelled = cancelled.replace(b"i64 stopped=linux_stop();", b"#check(linux_close(t)==0); i64 stopped=linux_stop();")
    exchange(program("cancel", cancelled), accepted=1, status=5)
    stale = cancelled.replace(b"#check(linux_close(t)==0); i64 stopped", b"i64 stopped")
    stale = stale.replace(acquire, b"    #check(linux_close(t)==0);\n"+acquire).replace(b"linux_timer(750)", b"linux_timer(5000)")
    exchange(program("stale", stale), accepted=1, status=11)
    full = timed.replace(acquire, b"""
    i64[16] ids=[0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0];
    usize i=0;
    while (i<16) { ids[i]=linux_timer(60000); #check(ids[i]>0); i=i+1; }
    outcome=linux_next(budget.until,0);
    while (i>0) { i=i-1; #check(linux_close(ids[i])==0); }""")
    exchange(program("full", full), count=3, replies=1, status=8)
    loop = text.replace(acquire, b"""
    i32 i=1;
    while (i<64 && outcome==0) { outcome=net.with_peer(server,budget); i=i+1; }
    #check(linux_next(budget.until,0)==-13);""").replace(b"linux_clock,5000,0", b"linux_clock,30000,0")
    exchange(program("all", loop), count=64, accepted=64)
    # Leaving early without an explicit stop still retires the private listener.
    early = text[:text.index(acquire)]+b"    if (outcome==0) { return 0; } return 1;\n}\n"
    exchange(program("exit", early), accepted=1)
    if audit:
        trap = early.replace(b"return 0; } return 1;", b"#check(false); return 0; } return 1;")
        exchange(program("trap", trap), accepted=1, status=101)
        calls = exchange(fault="sendto:error=EAGAIN:when=1")
        assert calls.count("sendto(")==5 and calls.count("POLLOUT")>=5, calls
        # Lose the second listener's address or fail its final release.
        # Neither failure can publish a new stream to the application.
        exchange(accepted=1, status=3, fault="getsockname:retval=0:when=3")
        exchange(replies=1, status=7, fault="close:error=EIO:when=2")


def listener_grants(stream, build, audit=False):
    flag = "--tcp-listen"
    header = b"module incoming; #extern_c i64 linux_incoming(i64 until,i64 timer);"
    empty = header + b" i32 main(){return 0;}"
    peer = b"#extern_c i64 linux_peer(i64 until,i64 timer);"
    for wrong in (empty.replace(b"i64 timer", b"u64 timer"), empty.replace(b"i64 until,i64 timer", b"i64 until"),
                  empty.replace(b"module incoming;", b"module incoming;"+peer), empty + peer):
        assert command([stream, MODE], wrong, status=1).startswith(b"E0400")
    assert command([stream, MODE+"-tls"], empty, status=1).startswith(b"E0400")
    assert command([stream, "--modules"], empty, status=1).startswith(b"E0700")
    plain = command([stream, MODE], empty.replace(b"linux_incoming(i64 until,i64 timer)", b"linux_clock()"))
    assert b"@incom187" not in plain and b"--tcp-listen" not in plain
    run(build("no-listener", plain), flag, "4:7f000002:1", status=2)
    ir = project(stream, MODE+"-project", incoming_example().replace(
        b"if (outcome==0)", b"#check(linux_incoming(budget.until,0)==-13); if (outcome==0)"))
    assert b"--tcp-listen" in ir and b"--tcp-peer" not in ir
    app = build("incoming", ir)
    run(app, status=3)
    for invalid in ("", "4:00000000:9", "4:ffffffff:9", "4:7f000002:0", "4:7F000002:9",
                    "4:7f000002:65536", "4:7f000002:01", "6:"+"0"*32+":9", "6:ff00"+"0"*28+":9",
                    "6:fe80"+"0"*28+":9", "6:"+"0"*20+"ffff7f000002:9"):
        run(app, flag, invalid, status=2)
    pin = local_pin(socket.AF_INET, "127.0.0.2")
    for args in ((flag,), ("--tcp-peer", pin), (flag, pin, "--tcp-peer", pin),
                 (flag, pin, "--input-file", "ignored"), (flag, pin, flag, pin)):
        run(app, *args, status=2)

    log = app.parent / "incoming.trace"
    trace = [shutil.which("strace"), "-qq", "-o", log, "-e", "trace=network,poll,close,read"] if audit else []

    def exchange(exe, family, host, status=0, fault=None):
        pin = local_pin(family, host)
        inject = ["-e", "inject=" + fault] if fault else []
        incoming_exchange([*trace, *inject, exe, flag, pin], host, pin,
                          status=status, audit=log if audit else None, env={"PATH": ""})
        if audit:
            calls = log.read_text()
            assert not fault or "(INJECTED)" in calls, calls
            fd, = re.findall(r"^socket\(.*SOCK_CLOEXEC\|SOCK_NONBLOCK.*\) += (\d+)$", calls, re.M)
            other, = re.findall(r"^accept4\(.*SOCK_CLOEXEC\|SOCK_NONBLOCK.*\) += (\d+)$", calls, re.M)
            assert calls.count("bind(") == calls.count("listen(") == 1
            assert "connect(" not in calls and "getpeername(" not in calls
            assert calls.count("close("+fd+")") == calls.count("close("+other+")") == 1
            if family == socket.AF_INET6:
                assert calls.count("IPV6_V6ONLY, [1], 4) = 0") == 1
            if status:
                assert "sendto(" not in calls and "read(" not in calls, calls
            else:
                assert calls.index("getsockname("+fd+",") < calls.index("listen(")
                assert calls.index("close("+fd+")") < calls.index("getsockname("+other+",") < calls.index("read(")
                assert calls.count("sendto(") == 2 and '"ng", 2)' in calls

    for family, host in ((socket.AF_INET, "127.0.0.2"), (socket.AF_INET6, "::1")):
        exchange(app, family, host)
    if audit:
        exchange(app, socket.AF_INET, "127.0.0.2", fault="accept4:error=EAGAIN:when=1")
        exchange(app, socket.AF_INET, "127.0.0.2", 1, "close:error=EIO:when=1")
        exchange(app, socket.AF_INET, "127.0.0.2", 1, "getsockname:error=EIO:when=2")

    # Corrupt the observed local port, never the address supplied to bind.
    anchor = b"  %status = call i64 @incom185"
    fault = (b"  %addr = inttoptr i64 %target to ptr\n"
             b"  %port = getelementptr i8, ptr %addr, i64 2\n"
             b"  %orig = load i8, ptr %port\n  %bad = xor i8 %orig, 1\n"
             b"  store i8 %bad, ptr %port\n")
    assert ir.count(anchor) == 1
    wrong = build("listen-wrong-port", ir.replace(anchor, fault+anchor))
    run(*trace, wrong, flag, pin, status=3)
    if audit:
        calls = log.read_text()
        assert "bind(" in calls and "listen(" not in calls and calls.count("close(") == 1

    probe = header + b"""
#extern_c i64 linux_timer(i32 ms);
#extern_c i64 linux_clock();
#extern_c i64 linux_close(i64 key);
i32 main(){
    i64 start=linux_clock();
    TEST
    #check(linux_incoming(start+2000,0)==-13);
    return 0;
}"""

    def failure(code, pin, bound):
        checker = build("failed-incoming", command([stream, MODE], probe.replace(b"TEST", code)))
        run(*trace, checker, flag, pin)
        if audit:
            calls = log.read_text()
            assert calls.count("bind(") == int(bound), calls
            if bound:
                fd, = re.findall(r"^socket\(.*\) += (\d+)$", calls, re.M)
                assert calls.count("close("+fd+")") == 1
            else:
                assert "socket(" not in calls

    failure(b"#check(linux_incoming(start,0)==-110);", pin, False)
    failure(b"#check(linux_incoming(start+120000,0)==-22);", pin, False)
    failure(b"#check(linux_incoming(start+2000,42)==-9);", pin, False)
    failure(b"i64 key=linux_timer(1); while(linux_clock()<start+20){}"
            b"#check(linux_incoming(start+2000,key)==-125); #check(linux_close(key)==0);", pin, False)
    failure(b"i64 key=linux_timer(250); #check(linux_incoming(start+3000,key)==-125);"
            b"#check(linux_close(key)==0);", pin, True)
    failure(b"#check(linux_incoming(start+250,0)==-110);", pin, True)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as held:
        held.bind(("127.0.0.2", int(pin.rsplit(":", 1)[1])))
        failure(b"#check(linux_incoming(start+2000,0)==-98);", pin, True)


def process_pair_sources():
    # A real C100 listener services two independent C100 clients. The
    # first client cancels while the server waits for EOF. The second
    # completes both half-closes on a fresh stream from the same bind.
    server = batch_example().split(b"i64 respond(", 1)[0]+b"""
i64 respond(i64 key,i64 until,i64 timer) {
    auto io=net.Driver{clock:linux_clock,wait:linux_wait,read:linux_read,write:linux_write};
    auto budget=net.Budget{until:until,timer:timer};
    u8[4] request=[0,0,0,0];
    auto got=net.read_exact(io,key,view_mut(request,0,4),budget);
    #check(got.count==4 && got.error==0 && !got.eof);
    bool hold=request[0]==104;
    if (hold) { #check(request[1]==111 && request[2]==108 && request[3]==100); }
    else { #check(request[0]==112 && request[1]==105 && request[2]==110 && request[3]==103); }
    u8[4] reply=[80,73,78,71];
    auto prefix=net.write_all(io,key,view(reply,0,2),1,budget);
    #check(prefix.count==2 && prefix.error==0);
    // The first client must close on cancellation without sending another
    // byte. The second half-closes its write side before reading the reply.
    auto end=net.read_exact(io,key,view_mut(request,0,1),budget);
    #check(end.eof && end.error==0 && end.count==0);
    if (hold) { return 0; }
    auto tail=net.write_all(io,key,view(reply,2,4),1,budget);
    #check(tail.count==2 && tail.error==0);
    return linux_shutdown(key);
}
i32 main() {
    auto server=net.Service{clock:linux_clock,wait:linux_wait,next:linux_next,
                            close:linux_close,stop:linux_stop,handle:respond};
    auto budget=net.deadline_with(linux_clock,10000,0);
    auto served=net.serve_peers(server,2,budget);
    #check(served.error==0 && served.count==2);
    #check(linux_next(budget.until,0)==-13);
    return 0;
}
"""
    client = (NETWORK/"peer.c100").read_bytes().split(b"i64 exchange(", 1)[0]+b"""
#extern_c i64 linux_timer(i32 ms);
bool cancel(){return true;}

// Each driver call accepts only a single byte of the offered window.
i64 put(i64 key,slice<u8> data){return linux_write(key,view(data,0,1));}
i64 get(i64 key,slice_mut<u8> data){return linux_read(key,view_mut(data,0,1));}
i64 exchange(i64 key,i64 until,i64 timer) {
    auto io=net.Driver{clock:linux_clock,wait:linux_wait,read:get,write:put};
    auto budget=net.Budget{until:until,timer:timer};
    u8[4] request=[112,105,110,103];
    if (cancel()) {
        #check(timer>0);
        request[0]=104; request[1]=111; request[2]=108; request[3]=100;
    }
    auto sent=net.write_all(io,key,view(request,0,4),4,budget);
    #check(sent.count==4 && sent.error==0);
    if (!cancel()) { #check(linux_shutdown(key)==0); }
    u8[5] reply=[20,21,22,23,24];
    auto got=net.read_exact(io,key,view_mut(reply,0,5),budget);
    #check(reply[0]==80 && reply[1]==73 && reply[4]==24);
    if (cancel()) {
        #check(got.count==2 && got.error==-125 && !got.eof);
        #check(reply[2]==22 && reply[3]==23);
        return got.error;
    }
    #check(got.count==4 && got.error==0 && got.eof);
    #check(reply[2]==78 && reply[3]==71);
    return 0;
}
i64 release(i64 key) {
    #check(linux_close(key)==0 && linux_close(key)==-9);
    return 0;
}
i32 main() {
    i64 timer=0;
    if (cancel()) { timer=linux_timer(750); #check(timer>0); }
    auto client=net.Client{clock:linux_clock,wait:linux_wait,dial:linux_peer,
                           close:release,handle:exchange};
    auto budget=net.deadline_with(linux_clock,4000,timer);
    i64 outcome=net.with_peer(client,budget);
    #check(linux_peer(budget.until,timer)==-13);
    if (timer>0) { #check(linux_close(timer)==0); }
    if (outcome==-111) { return 4; }
    if (cancel()) { #check(outcome==-125); }
    else { #check(outcome==0); }
    return 0;
}
"""
    return server, client, client.replace(b"cancel(){return true;}", b"cancel(){return false;}")


# Drivers vary by key. A short read after progress sees the next original
# destination byte, so the fixtures need no globals or mutable closures.
DUPLEX_SCRIPT = b"""module scripted;
import std.net;

i64 tick(){return 10;}
i64 wait(i64 key,i64 timer,i32 direction,i32 ms) {
    if (ms==0) {
        #check(timer>0);
        if (timer==8 && direction==1) { return -125; }
        return -11;
    }
    if (key==7) { #check(ms==1 && direction==0); return -125; }
    #check(ms==20 && direction==1 && key==6);
    return -110;
}
i64 read(i64 key,slice_mut<u8> data) {
    #check(data.len>0 && data.len<=2);
    if (key==7) { return -11; }
    if (data[0]==21) {
        if (key==2) { return 0; }
        if (key==3) { return -104; }
        if (key==4) { return 3; }
    }
    data[0]=data[0]+10;
    return 1;
}
i64 write(i64 key,slice<u8> data) {
    #check(data.len>0 && data.len<=2);
    if (key==7) { return -4; }
    if (key==5) { return 0; }
    if (key==6) { return -11; }
    if (key==8) { return 3; }
    if (key==9 && data[0]==2) { return -32; }
    return 1;
}
void expect(i64 key,i64 timer,usize sent,usize got,i64 error,bool eof) {
    auto io=net.Driver{clock:tick,wait:wait,read:read,write:write};
    u8[3] request=[1,2,3];
    u8[4] reply=[20,21,22,23];
    auto outcome=net.duplex(io,key,view(request,0,3),view_mut(reply,0,3),2,
                           net.Budget{until:30,timer:timer});
    #check(outcome.sent==sent && outcome.received==got && outcome.error==error && outcome.eof==eof);
    usize i=0;
    while (i<4) {
        u8 x=cast<u8>(20+i);
        if (i<got) { x=x+10; }
        #check(reply[i]==x);
        i=i+1;
    }
}
i32 main(){
    expect(1,0,3,3,0,false);
    expect(2,0,3,1,0,true);
    expect(3,0,1,1,-104,false);
    expect(4,0,1,1,-5,false);
    expect(5,0,0,1,-5,false);
    expect(6,0,0,3,-110,false);
    expect(7,9,0,0,-125,false);
    expect(8,0,0,1,-5,false);
    expect(9,0,1,2,-32,false);
    expect(1,8,0,1,-125,false);
    auto io=net.Driver{clock:tick,wait:wait,read:read,write:write};
    auto budget=net.Budget{until:10,timer:0};
    u8[1] src=[1];
    u8[1] dst=[2];
    auto r=net.duplex(io,1,view(src,0,1),view_mut(dst,0,1),0,budget);
    #check(r.error==-22);
    r=net.duplex(io,1,view(src,0,1),view_mut(dst,0,1),65537,budget);
    #check(r.error==-22);
    r=net.duplex(io,0,view(src,0,1),view_mut(dst,0,1),1,budget);
    #check(r.error==-22);
    r=net.duplex(io,1,view(src,0,1),view_mut(dst,0,1),65536,budget);
    #check(r.error==-110 && r.received==0 && r.sent==0 && dst[0]==2);
    r=net.duplex(io,1,view(src,0,0),view_mut(dst,0,0),1,budget);
    #check(r.error==0 && r.received==0 && r.sent==0 && !r.eof);
    return 0;
}
"""


DUPLEX_ALIAS = b"""module alias;
import std.net;
i64 exchange(net.Driver io,i64 key,net.Budget budget) {
    u8[3] bytes=[1,2,3];
    auto both=net.duplex(io,key,view(bytes,0,2),view_mut(bytes,1,3),1,budget);
    return both.error;
}
i32 main(){return 0;}
"""


def duplex_sources(server,client):
    # Repeat the independent process and close checks with both peers
    # making progress in either direction before the client half-close.
    server = server.split(b"    auto got=",1)[0]+b"""
    u8[4] reply=[80,73,78,71];
    auto both=net.duplex(io,key,view(reply,0,2),view_mut(request,0,4),1,budget);
    #check(both.sent==2 && both.received==4 && both.error==0 && !both.eof);
    bool hold=request[0]==104;
    if (hold) { #check(request[1]==111 && request[2]==108 && request[3]==100); }
    else { #check(request[0]==112 && request[1]==105 && request[2]==110 && request[3]==103); }
    auto end="""+server.split(b"    auto end=",1)[1]
    client = client.split(b"    auto sent=",1)[0]+b"""
    u8[5] reply=[20,21,22,23,24];
    usize end=2;
    if (cancel()) { end=5; }
    auto both=net.duplex(io,key,view(request,0,4),view_mut(reply,0,end),4,budget);
    #check(both.sent==4 && both.received==2 && !both.eof);
    #check(reply[0]==80 && reply[1]==73 && reply[2]==22 && reply[3]==23 && reply[4]==24);
    if (cancel()) { #check(both.error==-125); return both.error; }
    #check(both.error==0 && linux_shutdown(key)==0);
    auto tail=net.duplex(io,key,view(request,0,0),view_mut(reply,2,5),2,budget);
    #check(tail.sent==0 && tail.received==2 && tail.eof && tail.error==0);
    #check(reply[2]==78 && reply[3]==71 && reply[4]==24);
    return 0;
}
i64 release("""+client.split(b"i64 release(",1)[1]
    return server, client, client.replace(b"cancel(){return true;}", b"cancel(){return false;}")


def process_pair(apps, audit=False):
    import time
    server, cancelled, complete = apps
    log = server.parent/"service-pair.log"
    client_log = server.parent/"client-pair.log"

    def trace(path):
        if not audit:
            return []
        return [shutil.which("strace"), "-qq", "-o", path, "-e", "trace=network,read,close,poll,timerfd_create"]

    options = dict(env={"PATH": ""}, preexec_fn=limit_descriptors, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    for family, host in ((socket.AF_INET, "127.0.0.2"), (socket.AF_INET6, "::1")):
        pin = local_pin(family, host)
        if audit:
            log.unlink(missing_ok=True)
        with subprocess.Popen([*trace(log), server, "--tcp-serve", pin, "2"], **options) as proc:
            try:
                deadline = time.monotonic()+5
                if audit:
                    while not log.exists() or not re.search(r"^listen\(.*\) += 0$", log.read_text(), re.M):
                        assert time.monotonic()<deadline and proc.poll() is None
                        time.sleep(0.005)
                for exe, body, reply in ((cancelled,"hold","PI"), (complete,"ping","PING")):
                    argv = trace(client_log)
                    if audit and exe==complete:
                        # Interrupt both directions after committing one byte.
                        argv += ["-e", "inject=sendto:error=EAGAIN:when=2", "-e", "inject=read:error=EINTR:when=2"]
                    while True:
                        result = subprocess.run([*argv, exe, "--tcp-peer", pin], **options, timeout=6)
                        if not audit and exe==cancelled and result.returncode==4 and time.monotonic()<deadline:
                            # Without syscall tracing the first process can race
                            # listen(). Only a refused connect gets a fresh grant.
                            assert proc.poll() is None
                            time.sleep(0.01)
                            continue
                        assert (result.returncode,result.stdout,result.stderr)==(0,b"",b""), result
                        break
                    if audit:
                        calls = client_log.read_text()
                        fd, = re.findall(r"^socket\(.*SOCK_CLOEXEC\|SOCK_NONBLOCK.*\) += (\d+)$", calls, re.M)
                        assert calls.count("connect(")==calls.count("getpeername(")==1, calls
                        assert "bind(" not in calls and "listen(" not in calls
                        assert calls.count("close("+fd+")")==1 and "EBADF" not in calls, calls
                        sent = re.findall(r'^sendto\('+fd+r', "(.)", 1, .*\) += 1$', calls, re.M)
                        got = re.findall(r'^read\('+fd+r', "(.)", 1\) += 1$', calls, re.M)
                        assert "".join(sent)==body and "".join(got)==reply, calls
                        if exe==cancelled:
                            timer, = re.findall(r"^timerfd_create\(.*\) += (\d+)$", calls, re.M)
                            assert calls.count("close("+timer+")")==1 and "shutdown(" not in calls, calls
                            assert calls.index("close("+fd+")")<calls.index("close("+timer+")")
                        else:
                            assert calls.count("(INJECTED)")==2 and calls.count("shutdown(")==1, calls
                            assert "EAGAIN" in calls and "EINTR" in calls, calls
                data = proc.communicate(timeout=6)
                assert proc.returncode==0 and data==(b"",b""), (proc.returncode,data)
            finally:
                if proc.poll() is None:
                    proc.kill()
        if audit:
            calls = log.read_text()
            assert calls.count("bind(")==calls.count("listen(")==1 and "connect(" not in calls, calls
            fds = re.findall(r"^(?:socket|accept4)\(.*SOCK_CLOEXEC\|SOCK_NONBLOCK.*\) += (\d+)$", calls, re.M)
            assert len(fds)==3 and calls.count("accept4(")==2 and "EBADF" not in calls, calls
            for fd in set(fds):
                assert calls.count("close("+fd+")")==fds.count(fd), calls
            assert calls.index("close("+fds[1]+")")<calls.rindex("accept4(")


def peer_grants(stream, build, audit=False):
    # Only the explicit plaintext import can accept a launcher grant.
    header = b"module peer; #extern_c i64 linux_peer(i64 until,i64 timer);"
    empty = header + b" i32 main(){return 0;}"
    plain = command([stream, MODE], empty.replace(b"linux_peer(i64 until,i64 timer)", b"linux_clock()"))
    assert b"@peert" not in plain and b"--tcp-peer" not in plain
    run(build("no-grant", plain), "--tcp-peer", "4:7f000002:1", status=2)
    assert command([stream, MODE+"-tls"], empty, status=1).startswith(b"E0400")
    assert command([stream, "--modules"], empty, status=1).startswith(b"E0700")

    # Only parse these arguments. This fixture never calls the dialer.
    raw = command([stream, MODE], empty)
    parser = build("pin", raw)
    for pin in ("4:c0000201:1", "6:20010db8000000000000000000000001:65535"):
        run(parser, "--tcp-peer", pin)
    for pin in ("", "5:7f000002:1", "4:7f0002:1", "4:7f0000002:1", "4:7F000002:1",
                "4:00000000:1", "4:00000001:1", "4:e0000001:1", "4:ffffffff:1",
                "6:"+"0"*32+":1", "6:"+"0"*24+"7f000002:1", "6:"+"0"*20+"ffff7f000002:1",
                "6:fe80"+"0"*27+"1:443", "6:ff02"+"0"*27+"1:443", "6:::1:443",
                *("4:7f000002:"+p for p in ("", "0", "01", "-1", "+1", "1 ", "65536", "123456"))):
        run(parser, "--tcp-peer", pin, status=2)
    run(parser, "--tcp-peer", status=2)
    run(parser, "--tcp-peer", "4:7f000002:1", "--input-file", "file", status=2)

    # Inspect the private address bytes for a nontrivial numeric peer
    # without passing them to a socket, including the high IPv6 half.
    marker = b"  store i64 %length, ptr @peer_length\n  ret void\n"
    assert raw.count(marker) == 1
    for family, host, port in ((socket.AF_INET, "192.0.2.1", 4660),
                               (socket.AF_INET6, "2001:db8:1234:abcd:45:7:fedc:9", 43981)):
        packed = socket.inet_pton(family, host)
        expected = family.to_bytes(2, "little") + port.to_bytes(2, "big")
        if family == socket.AF_INET6:
            expected += bytes(4)
        expected += packed
        fixture = f"""  %image = load i256, ptr @peer_target, align 1
  %same = icmp eq i256 %image, {int.from_bytes(expected, "little")}
  %code = select i1 %same, i32 0, i32 1
  call void @exit(i32 %code)
  unreachable
""".encode()
        check = build("packed-peer", raw.replace(marker, fixture))
        run(check, "--tcp-peer", ("6:" if len(packed)==16 else "4:")+packed.hex()+":"+str(port))

    sample = (NETWORK/"peer.c100").read_bytes()
    ir = project(stream, MODE+"-project", sample)
    run(build("unauthorized", ir), status=3)
    # Exercise the same one-use restriction after a successful dial.
    source = sample.replace(b"if (outcome==0)", b"#check(linux_peer(budget.until,0)==-13); if (outcome==0)")
    app = build("outbound", project(stream, MODE+"-project", source))

    def pin(server):
        host, port, *_ = server.getsockname()
        family = "4:" if server.family == socket.AF_INET else "6:"
        return family + socket.inet_pton(server.family, host).hex() + ":" + str(port)

    def exchange(server, exe, status):
        argv = [exe, "--tcp-peer", pin(server)]
        if audit:
            log = exe.parent / "peer_calls"
            argv = [shutil.which("strace"), "-qq", "-o", log, *argv]
        with subprocess.Popen(argv, env={"PATH": ""}, preexec_fn=limit_descriptors) as proc:
            with server.accept()[0] as conn:
                conn.settimeout(5)
                data = b""
                while part := conn.recv(32):
                    data += part
                    assert len(data) <= 4
                if status:
                    assert not data
                else:
                    assert data == b"ping"
                    conn.sendall(b"PING")
            assert proc.wait(timeout=5) == status

        if audit:
            calls = log.read_text()
            fd, = re.findall(r"^socket\(.*SOCK_CLOEXEC\|SOCK_NONBLOCK.*\) += (\d+)$", calls, re.M)
            assert re.findall(r"^connect\((\d+),", calls, re.M) == [fd], calls
            assert calls.count("close("+fd+")") == 1, calls
            assert not re.search(r"^(bind|listen|accept4|open|openat)\(", calls, re.M), calls
            if server.family == socket.AF_INET6:
                assert calls.count("IPV6_V6ONLY, [1], 4) = 0") == 1, calls
            if status:
                assert "sendto(" not in calls, calls
            else:
                assert calls.index("SO_ERROR") < calls.index("getpeername(") < calls.index("sendto(")

    # Corrupt getpeername only, never the destination passed to connect.
    # Family, port, address, length and IPv6 scope all participate.
    at = ir.index(b"  ret i64 %got", ir.index(b"define internal i64 @socket_peer("))
    for family, host, offsets in ((socket.AF_INET, "127.0.0.2", (0, 2, 7, 32)),
                                  (socket.AF_INET6, "::1", (8, 23, 24, 35))):
        with socket.socket(family, socket.SOCK_STREAM) as server:
            server.bind((host, 0))
            server.listen(1)
            server.settimeout(5)
            exchange(server, app, 0)
            for offset in offsets:
                fault = (b"  %loc = getelementptr i8, ptr %addr, i64 %d\n"
                         b"  %old = load i8, ptr %loc\n  %bad = xor i8 %old, 1\n"
                         b"  store i8 %bad, ptr %loc\n").replace(b"%d", str(offset).encode())
                exchange(server, build("wrong-peer", ir[:at]+fault+ir[at:]), 3)

            if family == socket.AF_INET:
                # Inject simultaneous stream and timer readiness. A
                # cancellation wins even when connect succeeded immediately.
                timed = sample.replace(b"i32 main()", b"#extern_c i64 linux_timer(i32 ms); i32 main()")
                timed = timed.replace(b"linux_clock,2000,0", b"linux_clock,2000,linux_timer(60000)")
                timed = timed.replace(b"outcome==-13", b"outcome==-125")
                unit = project(stream, MODE+"-project", timed)
                pos = unit.index(b"  ret i64 %status", unit.index(b"define internal i64 @poll_pair("))
                unit = unit[:pos] + b"  %both = select i1 %send, i64 2, i64 %status\n  ret i64 %both\n" + unit[unit.index(b"}", pos):]
                exchange(server, build("cancel-ready", unit), 3)

                # Advance the monotonic clock after the OS confirms the
                # peer. A late success must be closed before publication.
                delayed = project(stream, MODE+"-project", sample.replace(b"outcome==-13", b"outcome==-110"))
                pos = delayed.index(b"  ret i64 %got", delayed.index(b"define internal i64 @socket_peer("))
                delayed = delayed[:pos] + b"  store i1 true, ptr @late\n" + delayed[pos:]
                pos = delayed.index(b"  ret i64 %now", delayed.index(b"define internal i64 @peer_clock("))
                delayed = delayed[:pos] + b"""  %after = load i1, ptr @late
  %value = select i1 %after, i64 9223372036854775807, i64 %now
  ret i64 %value
""" + delayed[delayed.index(b"}", pos):]
                exchange(server, build("late-ready", delayed+b"\n@late = internal global i1 false\n"), 3)

    # An unused loopback listener must never see a connection attempt
    # after expiration, cancellation or a malformed timer. A bound socket
    # with no listener exercises the kernel's pending error path first.
    probe = header + b"""
#extern_c i64 linux_timer(i32 ms);
#extern_c i64 linux_clock();
#extern_c i64 linux_close(i64 key);
i32 main(){
    i64 start=linux_clock();
    #check(start>0);
    TEST
    #check(linux_peer(start+2000,0)==-13);
    return 0;
}"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.2", 0))

        def failure(check):
            unit = command([stream, MODE], probe.replace(b"TEST", check))
            run(build("failed-dial", unit), "--tcp-peer", pin(server))

        failure(b"#check(linux_peer(start+2000,0)==-111);")
        server.listen(1)
        server.setblocking(False)
        failure(b"#check(linux_peer(start,0)==-110);")
        failure(b"#check(linux_peer(start+120000,0)==-22);")
        failure(b"#check(linux_peer(start+2000,42)==-9);")
        failure(b"i64 key=linux_timer(2); #check(key>0); i64 now=linux_clock();"
                b"while(linux_clock()<now+10){} #check(linux_peer(now+2000,key)==-125);"
                b"#check(linux_close(key)==0);")
        try:
            server.accept()[0].close()
            raise AssertionError("unexpected connection")
        except BlockingIOError:
            pass


# The launch descriptor remains private until linux_file consumes it.
# Exhaust all table slots, then make room and check that a failed call
# consumed the grant even if Linux reported an interrupted close.
FILE_PRESSURE = b"""module files;
#extern_c i64 linux_timer(i32 ms);
#extern_c i64 linux_close(i64 key);
#extern_c i64 linux_file();
i32 main(){
    i64[16] timers=[0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0];
    usize i=0;
    while (i<16) {
        timers[i]=linux_timer(60000);
        #check(timers[i]>0);
        i=i+1;
    }
    #check(linux_file()== -24);
    while (i>0) {
        i=i-1;
        #check(linux_close(timers[i])==0);
    }
    #check(linux_file()== -13);
    return 0;
}
"""


def file_grants(folder, app, trace):
    path = folder / "--input-file"
    path.write_bytes(b"data")
    flag = path.name
    error = b"c100: expected a regular input file\n"
    for args, status, err in [
            ((flag,), 2, b""), ((flag, flag, flag), 2, b""),
            (("--input-fil", flag), 2, b""), (("--input-fileX", flag), 2, b""),
            ((flag, "absent"), 2, error), ((flag, "."), 2, error),
            ((flag, flag), 0, b"")]:
        p = subprocess.run([app, *args], cwd=folder, env={"PATH": ""}, timeout=10,
                           stdin=subprocess.DEVNULL, capture_output=True, preexec_fn=lambda: os.close(0))
        assert (p.returncode, p.stdout, p.stderr) == (status, b"", err), (args, p)
    if not trace:
        return
    log = folder / "grant.log"
    prefix = [shutil.which("strace"), "-qq", "-o", log,
              "-e", "trace=open,fstat,close,timerfd_create"]
    run(*prefix, app, "--input-fileX", path, status=2)
    assert not log.read_text()
    run(*prefix, "-e", "inject=close:error=EINTR:when=1", app, flag, path)
    calls = log.read_text()
    opened = re.findall(r"^(?:open|timerfd_create)\(.*\) += (\d+)$", calls, re.M)
    closed = re.findall(r"^close\((\d+)\)", calls, re.M)
    assert len(opened) == 17 and closed == opened[:1] + opened[1:][::-1], calls
    assert calls.count("(INJECTED)") == 1, calls


def exercise(folder, app):
    path = folder / "one request.bin"
    run(app)
    for payload, code in ((b"", 1), (b"\4ping", 0), (b"\4pin", 1), (b"\4ping!", 1), (b"\4pong", 1)):
        path.write_bytes(payload)
        run(app, "--input-file", path, status=code)
        assert path.read_bytes() == payload
    for bad in (folder, folder / "absent", folder / "symlink", folder / "fifo"):
        run(app, "--input-file", bad, status=2)
    run(app, path, status=2)
    run(app, "--file", path, status=2)
    run(app, "--input-file", path, path, status=2)


def malformed_clock(stream, mode):
    # The syscall reports success but nanoseconds are outside timespec.
    # Keep the Linux adapter's slice check and the real conversion policy.
    module = command([stream, mode], b"""
module fault;
#extern_c i64 linux_clock();
i32 main(){ #check(linux_clock()== -75); return 0; }
""")
    syscall = (b'  %status = call i64 asm sideeffect "syscall", '
               b'"={rax},{rax},{rdi},{rsi},~{rcx},~{r11},~{memory}"(i64 228, i64 %id, ptr %now)')
    assert module.count(syscall) == 1
    return module.replace(syscall, b"""  store i64 1, ptr %now
  %ns = getelementptr i64, ptr %now, i64 1
  store i64 1000000000, ptr %ns
  %status = add i64 0, 0""")


def verify_binds(calls, v6, count):
    # Only bind gets port zero. A subsequent endpoint observation must
    # carry the port allocated by the kernel.
    bindings = re.findall(r"\bbind\(.*", calls)
    assert len(bindings) == count, bindings
    for call in bindings:
        if v6:
            assert "sa_family=AF_INET6, sin6_port=htons(0)" in call, call
            assert re.search(r"sin6_flowinfo=(?:htonl\(0\)|0),", call), call
            assert 'inet_pton(AF_INET6, "::1"' in call and "sin6_scope_id=0" in call, call
            assert re.search(r"\}, 28\) += 0$", call), call
        else:
            assert "sa_family=AF_INET, sin_port=htons(0)" in call, call
            assert 'inet_addr("127.0.0.1")' in call, call
            assert re.search(r"\}, 16\) += 0$", call), call


def verify_family(calls, v6, transport, minimum):
    verify_binds(calls, v6, 1 if transport == "STREAM" else 2)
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
    # Check real partial progress before the idle timer is armed. Body
    # reads can fragment arbitrarily and must leave room for the header.
    peer, = re.findall(r"\baccept4\(.*\) += (\d+)$", calls, re.M)
    client, = re.findall(r"\bconnect\((\d+),", calls)
    observed = re.findall(r"\b(getsockname|getpeername)\((\d+),", calls)
    assert observed[-4:] == [("getsockname", client), ("getpeername", peer),
                             ("getsockname", peer), ("getpeername", client)], observed
    timers = list(re.finditer(r"\btimerfd_create\(CLOCK_MONOTONIC", calls))
    reads = list(re.finditer(rf"\bread\({peer}, .*, (\d+)\) += (\d+)$", calls, re.M))
    assert len(timers) == 2 and len(reads) >= 3, calls
    assert reads[0].groups() == ("5", "1") and reads[-1].groups() == ("1", "0"), calls
    assert timers[0].start() < reads[0].start() < timers[1].start() < reads[1].start(), calls
    remaining = 4
    for chunk in reads[1:-1]:
        offered, received = map(int, chunk.groups())
        assert offered == remaining and 0 < received <= remaining, calls
        remaining -= received
    assert remaining == 0
    assert calls.count("MSG_NOSIGNAL") == 6 and calls.count("SHUT_WR") == 2
    opened = re.findall(r"\b(?:open|socket|accept4|timerfd_create)\(.*\) += (\d+)$", calls, re.M)
    closed = re.findall(r"\bclose\((\d+)\) += 0$", calls, re.M)
    assert len(opened) == 6 and sorted(opened) == sorted(closed), (opened, closed)

    # Interrupt the content read and the EOF probe independently.
    # The one-shot grant is acquired before network descriptors and
    # must be released before sending any request, even on failure.
    for when in (1, 2):
        for error in ("EINTR", "EAGAIN", "EIO", "EACCES"):
            failed = error in ("EIO", "EACCES")
            run(shutil.which("strace"), "-qq", "-o", log, "-e",
                f"inject=read:error={error}:when={when}", app, "--input-file", path,
                status=int(failed))
            calls = log.read_text()
            assert calls.count("INJECTED") == 1
            fd, = re.findall(r"\bopen\(.*\) += (\d+)$", calls, re.M)
            release = calls.index(f"close({fd})")
            prefix = calls[:release]
            assert "INJECTED" in prefix and "sendto(" not in prefix
            assert prefix.count(f"read({fd},") == (when if failed else 3), prefix
            if failed:
                assert "sendto(" not in calls and "timerfd_create(" not in calls
                assert calls.count(f"close({fd})") == 1


def trace_late(folder, app, grant):
    log = folder / "late.log"
    run(shutil.which("strace"), "-qq", "-o", log, app, "--input-file", grant)
    calls = log.read_text()
    # No extra accept or transfer ran on a stale readiness indication.
    assert calls.count("accept4(") == 1 and calls.count("read(") == 4, calls
    assert calls.count("sendto(") == 4 and calls.count("recvfrom(") == 1, calls
    active = set()
    for line in calls.splitlines():
        opened = re.match(r"(?:open|socket|accept4|timerfd_create)\(.*\) += (\d+)$", line)
        if opened:
            fd = opened.group(1)
            assert fd not in active, line
            active.add(fd)
        closed = re.match(r"close\((\d+)\) += 0$", line)
        if closed:
            active.remove(closed.group(1))
    assert not active, calls


def trace_server(folder, app):
    """A retry on the second accept must not repeat the first handler."""
    log = folder / "server.log"
    for code in ("EINTR", "EAGAIN"):
        run(shutil.which("strace"), "-qq", "-o", log, "-e",
            f"inject=accept4:error={code}:when=2", app)
        calls = log.read_text()
        assert calls.count("INJECTED") == 1 and calls.count("accept4(") == 5, calls
        # The OS can immediately reuse an integer after close. Track
        # consecutive lifetimes, including the failed handler at EOF.
        active, peer, count = set(), None, 0
        for line in calls.splitlines():
            opened = re.match(r"(socket|timerfd_create|accept4)\(.*\) += (\d+)$", line)
            if opened:
                kind, fd = opened.groups()
                assert fd not in active, line
                active.add(fd)
                if kind == "accept4":
                    assert peer is None, line
                    peer = fd
                    count += 1
            closed = re.match(r"close\((\d+)\) += 0$", line)
            if closed:
                fd = closed.group(1)
                active.remove(fd)
                if fd == peer:
                    peer = None
        assert count == 4 and not active and peer is None, calls


def trace_rollback(folder, app):
    # Every failed acquisition releases the earlier handles. A failed
    # exchange still retires all three stream and listener resources.
    log = folder / "rollback.log"
    for call, code, count, when in (
            ("socket", "EMFILE", 0, 1), ("bind", "EADDRINUSE", 1, 1),
            ("listen", "EACCES", 1, 1), ("connect", "ECONNREFUSED", 2, 1),
            ("getsockname", "EIO", 3, 2), ("getpeername", "EIO", 3, 2),
            ("getsockname", "EIO", 3, 3), ("getpeername", "EIO", 3, 3),
            ("accept4", "EMFILE", 2, 1), ("timerfd_create", "EMFILE", 3, 1),
            ("timerfd_settime", "EINVAL", 4, 1), ("sendto", "EPIPE", 4, 1),
            # Fail after the first byte, including both idle timer paths.
            ("timerfd_create", "EMFILE", 4, 2), ("timerfd_settime", "EINVAL", 5, 2),
            ("sendto", "EPIPE", 5, 2), ("read", "EIO", 5, 2)):
        run(shutil.which("strace"), "-qq", "-o", log, "-e", f"inject={call}:error={code}:when={when}",
            app, status=1)
        calls = log.read_text()
        assert calls.count("INJECTED") == 1, calls[-600:]
        if call in ("getsockname", "getpeername"):
            assert "sendto(" not in calls and "timerfd_create(" not in calls, calls
        opened = re.findall(r"\b(?:socket|accept4|timerfd_create)\(.*\) += (\d+)$", calls, re.M)
        closed = re.findall(r"\bclose\((\d+)\) += 0$", calls, re.M)
        assert len(opened) == count and opened[::-1] == closed, (call, when, opened, closed)

    # A retryable error on the first body read must not lose the header.
    for code in ("EINTR", "EAGAIN"):
        run(shutil.which("strace"), "-qq", "-o", log, "-e", f"inject=read:error={code}:when=2", app)
        assert log.read_text().count("INJECTED") == 1


def trace_dial_rollback(folder, app):
    log = folder / "dial-rollback"
    run(shutil.which("strace"), "-qq", "-o", log,
        "-e", "inject=getsockname:retval=0:when=1",
        "-e", "inject=getsockopt:retval=0:when=1",
        "-e", "inject=getpeername:retval=0:when=1", app)
    calls = log.read_text()
    assert calls.count("INJECTED") == 3, calls
    # Missing address cannot create a socket. Missing SO_ERROR must
    # suppress the peer query. Successful probes borrow both streams.
    assert re.findall(r"^(socket|getsockname|connect|getsockopt|getpeername|close)\(", calls, re.M) == [
        "socket", "getsockname", "getsockname", "socket", "connect",
        "getsockopt", "getsockopt", "getpeername", "getsockopt", "getpeername",
        "getsockopt", "getpeername", "close", "close", "close"], calls
    opened = re.findall(r"^(?:socket|accept4)\(.*\) += (\d+)$", calls, re.M)
    closed = re.findall(r"^close\((\d+)\) += 0$", calls, re.M)
    assert len(opened) == 3 and opened[::-1] == closed, calls


def missing_port(ir):
    start = ir.index(b"define internal i64 @peer_accept(")
    end = ir.index(b"  ret i64 %peer\n", start)
    return ir[:end] + b"""  %port = getelementptr i16, ptr %addr, i32 1
  store i16 0, ptr %port
""" + ir[end:]


def trace_missing_port(folder, app):
    log = folder / "missing-port.trace"
    run(shutil.which("strace"), "-qq", "-o", log, app)
    calls = log.read_text()
    assert len(re.findall(r"^accept4\(.*\) += (\d+)\nclose\(\1\) += 0$", calls, re.M)) == 2, calls
    opened = re.findall(r"^(?:socket|accept4)\(.*\) += (\d+)$", calls, re.M)
    closed = re.findall(r"^close\((\d+)\) += 0$", calls, re.M)
    assert len(opened) == 5 and sorted(opened) == sorted(closed), calls


def trace_stream_rollback(folder, app):
    # First accept returns no sockaddr and an unused descriptor number.
    # The attempted close fails, preserving the original denial. Then
    # exercise a short send and a read reporting more than requested.
    log = folder / "stream-rollback"
    run(shutil.which("strace"), "-qq", "-o", log,
        "-e", "inject=accept4:retval=29:when=1",
        "-e", "inject=sendto:retval=1:when=1",
        "-e", "inject=read:retval=3:when=1", app)
    calls = log.read_text()
    assert calls.count("INJECTED") == 3 and calls.count("close(29)") == 1, calls
    assert calls.count("sendto(") == 2 and calls.count("read(") == 2, calls
    accepted = re.findall(r"^accept4\(.*\) += (\d+)$", calls, re.M)
    assert len(accepted) == 2, calls
    # The full-table rejection must retire the peer before any timer.
    assert re.search(r"^accept4\(.*\) += (\d+)\nclose\(\1\) += 0$", calls, re.M), calls
    opened = re.findall(r"^(?:socket|accept4|timerfd_create)\(.*\) += (\d+)$", calls, re.M)
    closed = re.findall(r"^close\((\d+)\) += 0$", calls, re.M)
    assert len(opened) == 19 and sorted(opened) == sorted(closed), calls


def missing_udp_port(ir):
    # Send, receive, retry. Clear only the first receive's peer port,
    # after a real getsockname. The retry must see the queued datagram.
    start = ir.index(b"define internal i64 @socket_name(")
    end = ir.index(b"  ret i64 %got\n", start)
    prefix = ir[:start] + b"@namecalls = internal global i32 0\n" + ir[start:end]
    return prefix + b"""  %count = load i32, ptr @namecalls
  %next = add i32 %count, 1
  store i32 %next, ptr @namecalls
  %second = icmp eq i32 %next, 2
  %port = getelementptr i16, ptr %addr, i32 1
  %actual = load i16, ptr %port
  %response = select i1 %second, i16 0, i16 %actual
  store i16 %response, ptr %port
""" + ir[end:]


def trace_missing_udp_port(folder, app):
    log = folder / "udp-port.trace"
    run(shutil.which("strace"), "-qq", "-o", log, app)
    calls = log.read_text()
    assert calls.count("getsockname(") == 3, calls
    assert calls.count("sendto(") == calls.count("recvfrom(") == 1, calls
    assert calls.count("close(") == 2, calls


def trace_address_rollback(folder, app):
    # Pretend success without filling the address. The first getsockname
    # belongs to send, the second to the receive whose peer is unknown.
    log = folder / "missing-address"
    for fault, reads in (("getsockname:retval=0:when=2", 1), ("recvfrom:retval=1:when=1", 2)):
        run(shutil.which("strace"), "-qq", "-o", log, "-e", "inject="+fault, app)
        calls = log.read_text()
        assert calls.count("INJECTED") == 1 and calls.count("recvfrom(") == reads, calls
        assert calls.count("sendto(") == 1 and calls.count("close(") == 2, calls


def trace_packets(folder, app, count, v6=False):
    log = folder / "packets"
    run(shutil.which("strace"), "-qq", "-f", "-o", log, app)
    calls = log.read_text()
    verify_family(calls, v6, "DGRAM", 8)
    assert calls.count("sendto(") == count and calls.count("recvfrom(") == count
    assert calls.count("MSG_TRUNC") == count and calls.count("MSG_NOSIGNAL") == count
    assert calls.count("execve(") == 1 and "open(" not in calls and "openat(" not in calls
    opened = re.findall(r"\b(?:socket|timerfd_create)\(.*\) += (\d+)$", calls, re.M)
    closed = re.findall(r"\bclose\((\d+)\) += 0$", calls, re.M)
    assert len(opened) == 3 and opened[::-1] == closed, (opened, closed)

    # The second bind can fail after the server was acquired. A failed
    # client close must not cause a retry or skip closing the server.
    for fault, count in (("socket:error=EMFILE:when=2", 1), ("bind:error=EADDRINUSE:when=2", 2),
                         ("timerfd_create:error=EMFILE:when=1", 2), ("sendto:error=EIO:when=1", 3),
                         ("close:error=EIO:when=2", 3)):
        run(shutil.which("strace"), "-qq", "-o", log, "-e", "inject="+fault, app, status=1)
        calls = log.read_text()
        assert calls.count("INJECTED") == 1, calls
        if count < 3:
            assert "sendto(" not in calls and "recvfrom(" not in calls
        opened = re.findall(r"^(?:socket|timerfd_create)\(.*\) += (\d+)$", calls, re.M)
        attempts = re.findall(r"^close\((\d+)\)", calls, re.M)
        assert len(opened) == count and opened[::-1] == attempts, (fault, opened, attempts)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stream", required=True, type=Path)
    parser.add_argument("--zero", type=Path)
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    tools = tool_env()
    pair_sources = process_pair_sources()
    both_sources = duplex_sources(*pair_sources[:2])
    if args.zero:
        command([args.zero, "prove", ROOT / "std/dns.c100", "--strict", "--json"])
        with tempfile.TemporaryDirectory(dir=ROOT/"build") as tmp:
            probe=Path(tmp)/"service.c100"
            for source in (*pair_sources,*both_sources):
                probe.write_bytes(source)
                command([args.zero, "check", probe, "--json"])
            probe.write_bytes(DUPLEX_ALIAS)
            assert b"E0500" in command([args.zero,"check",probe],status=1)
            for source in (SERVICE_SCRIPT,DUPLEX_SCRIPT):
                probe.write_bytes(source)
                assert command([args.zero, "run", probe, "--print-result"])==b"0\n"
        for name in ("loopback.c100", "datagrams.c100", "resolver.c100", "peer.c100"):
            command([args.zero, "check", NETWORK / name, "--json"])
        for name in ("wire.c100", "partial.c100"):
            command([args.zero, "check", NETWORK.parent / name, "--json"])
    refusals(args.stream)
    bad_clock = malformed_clock(args.stream, MODE)
    read_only = command([args.stream, MODE], FILE_PRESSURE)
    # The bundled format lacks an installation grant. Reject attempts
    # to supply the standard transport there even with matching bytes.
    fake = APP + b"\0" + (ROOT/"std/net.c100").read_bytes() + b"\0" + (NETWORK/"frames.c100").read_bytes()
    assert command([args.stream, MODE], fake, status=1).startswith(b"E0301")
    assert command([args.stream, "--modules"], RESOURCES, status=1).startswith(b"E0700")
    processes = [project(args.stream, MODE+"-project", source) for source in pair_sources]
    duplex = [project(args.stream, MODE+"-project", source) for source in both_sources]
    assert project(args.stream, "--project", DUPLEX_ALIAS, status=1).startswith(b"E0500")
    assert project(args.stream, "--interpret-project", DUPLEX_SCRIPT) == b"0\n"
    duplex_script = project(args.stream, "--project", DUPLEX_SCRIPT)
    app = project(args.stream, MODE+"-project", APP)
    assert b"define internal i64 @c100_import_linux_listen" in app
    assert b"define i32 @main(" not in app and b"declare i64 @c100_import_" not in app
    packets = project(args.stream, MODE+"-project", UDP)
    wire = project(args.stream, "--project", DNS_CHECKS)
    limits = project(args.stream, "--project", dns_limits())
    resolver = project(args.stream, MODE+"-project", RESOLVER)
    datagrams = command([args.stream, MODE], DATAGRAMS)
    resources = command([args.stream, MODE], RESOURCES)
    exhausted = command([args.stream, MODE], EXHAUSTED)
    initial = b"@sequence = internal global i64 1\n"
    assert exhausted.count(initial) == 1
    exhausted = exhausted.replace(initial, b"@sequence = internal global i64 9223372036854775806\n")
    bounds = command([args.stream, MODE], READ + b"i64 n=linux_read(1,view_mut(a,0,2)); return 0;}")
    scripted = project(args.stream, "--project", SCRIPTED)
    assert project(args.stream, "--interpret-project", PAIR_SCRIPT) == b"0\n"
    pair_script = project(args.stream, "--project", PAIR_SCRIPT)
    assert project(args.stream, "--interpret-project", SERVICE_SCRIPT) == b"0\n"
    service_script = project(args.stream, "--project", SERVICE_SCRIPT)
    pair_limits = [project(args.stream, MODE+"-project", source)
                   for source in (PAIR_LIMIT, ipv6(PAIR_LIMIT))]
    v6 = [project(args.stream, MODE+"-project", ipv6(source)) for source in (APP, UDP, RESOLVER)]
    v6 += [command([args.stream, MODE], ipv6(source)) for source in (DATAGRAMS, RESOURCES)]
    pressure = [project(args.stream, MODE+"-project", source)
                for source in (PRESSURE, ipv6(PRESSURE))]
    late = [project(args.stream, MODE+"-project", src) for src in (LATE, ipv6(LATE))]
    servers = [project(args.stream, MODE+"-project", src) for src in (SERVER, ipv6(SERVER))]
    paired = [command([args.stream, MODE], src) for src in (PAIRED, ipv6(PAIRED))]
    mixed = command([args.stream, MODE], MIXED)
    denied = command([args.stream, MODE], V6_FAILURE)
    assert project(args.stream, "--project", ipv6(APP), status=1).startswith(b"E0700")
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        (folder / "symlink").symlink_to("one request.bin")
        os.mkfifo(folder / "fifo")
        for level in (0, 2):
            def build(label, ir):
                return compile_module(folder, label, ir, level, tools)[1]

            assert command([build("bounds", bounds)], status=101).startswith(b"T0006")
            process_pair([build(f"process-{i}", ir) for i, ir in enumerate(processes)], args.trace)
            process_pair([build(f"duplex-{i}", ir) for i, ir in enumerate(duplex)], args.trace)
            run(build("duplex-script", duplex_script))
            peer_grants(args.stream, build, args.trace)
            listener_grants(args.stream, build, args.trace)
            batch_grants(args.stream, build, args.trace)
            resolver_grants(args.stream, build, args.trace)
            udp_grants(args.stream, build, args.trace)
            run(build("scripted", scripted))
            run(build("bad-clock", bad_clock))
            file_grants(folder, build("grant", read_only), args.trace)
            run(build("pair-script", pair_script))
            run(build("service-script", service_script))
            for index, ir in enumerate(late):
                grant = folder / "tick"
                grant.write_bytes(b"")
                app_late = build(f"late{index}", ir)
                run(app_late, "--input-file", grant)
                if args.trace:
                    trace_late(folder, app_late, grant)
            for index, server in enumerate(servers):
                serving = build(f"serve{index}", server)
                run(serving)
                if args.trace:
                    trace_server(folder, serving)
            for index, ir in enumerate(pair_limits):
                run(build(f"pair-limit-{index}", ir))
            run(build("resources", resources))
            capped = build("exhausted", exhausted)
            run(capped)
            run(build("messages", datagrams))
            run(build("wire", wire))
            run(build("wire-limits", limits))
            dns = build("resolver", resolver)
            run(dns)
            udp = build("udp", packets)
            run(udp)
            exe = build("loopback", app)
            exercise(folder, exe)
            run(build("mixed", mixed))
            for index, ir in enumerate(paired):
                run(build(f"paired-{index}", ir))
            for index, ir in enumerate(pressure):
                run(build(f"pressure-{index}", ir))
            tcp6, udp6, dns6, messages6, resources6 = [
                build("ipv6-" + str(i), ir) for i, ir in enumerate(v6)]
            exercise(folder, tcp6)
            for program in (udp6, dns6, messages6, resources6):
                run(program)
            if args.trace:
                for source in (DIAL_ROLLBACK, ipv6(DIAL_ROLLBACK)):
                    trace_dial_rollback(folder, build("dial", command([args.stream, MODE], source)))
                for source in (ZERO_PORT, ipv6(ZERO_PORT)):
                    ir = command([args.stream, MODE], source)
                    trace_missing_port(folder, build("missing-port", missing_port(ir)))
                for source in (STREAM_ROLLBACK, ipv6(STREAM_ROLLBACK)):
                    trace_stream_rollback(folder, build("stream", command([args.stream, MODE], source)))
                for source in (MISSING_ADDRESS, ipv6(MISSING_ADDRESS)):
                    ir = command([args.stream, MODE], source)
                    trace_address_rollback(folder, build("address", ir))
                    trace_missing_udp_port(folder, build("udp-port", missing_udp_port(ir)))
                log = folder / "exhausted.log"
                run(shutil.which("strace"), "-qq", "-o", log, "-e", "timerfd_create,close", capped)
                calls = log.read_text()
                assert calls.count("timerfd_create(") == calls.count("close(") == 49, calls[:500]
                log = folder / "setup"
                run(shutil.which("strace"), "-qq", "-o", log, "-e", "inject=setsockopt:error=EPERM",
                    build("denied", denied))
                calls = log.read_text()
                assert calls.count("INJECTED") == calls.count("close(") == 48 and "bind(" not in calls
                trace(folder, tcp6, True)
                trace_packets(folder, udp6, 3, True)
                trace_packets(folder, dns6, 8, True)
                trace(folder, exe)
                trace_rollback(folder, exe)
                trace_rollback(folder, tcp6)
                trace_packets(folder, udp, 3)
                trace_packets(folder, dns, 8)
    print("Checked C100 IPv4 and IPv6 TCP and UDP loopback, DNS, peer and file grants, deadlines and cancellation at O0 and O2")


if __name__ == "__main__":
    main()
