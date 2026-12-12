"""Relay Bonjour queries from individual authenticated VPN peers to on-link LANs."""
import ctypes
import ipaddress
import secrets
import select
import socket
import struct
import threading
import time
from contextlib import ExitStack


GROUP = '224.0.0.251'
REPLY_PORT = 35353
SERVICES = {b'_airplay', b'_raop', b'_companion-link', b'_ipp', b'_ipps', b'_printer'}
MAX_PACKET = 9000


def labels_at(packet, offset):
    labels, seen, end, size = [], set(), None, 1
    while True:
        if offset in seen or offset >= len(packet):
            raise ValueError()
        seen.add(offset)
        length = packet[offset]
        if length == 0:
            return labels, end if end is not None else offset + 1
        if length & 192 == 192:
            if offset + 1 >= len(packet):
                raise ValueError()
            pointer = ((length & 63) << 8) | packet[offset+1]
            if pointer >= offset:
                raise ValueError()
            if end is None:
                end = offset + 2
            offset = pointer
            continue
        size += length + 1
        if length > 63 or offset + 1 + length > len(packet) or size > 255:
            raise ValueError()
        labels.append(packet[offset+1:offset+1+length])
        offset += length + 1


def questions(packet):
    """Rebuild only local AirPlay/printing questions. Never forward a VPN payload verbatim."""
    if not 12 <= len(packet) <= MAX_PACKET:
        return b''
    _, flags, count, _, _, _ = struct.unpack_from('!6H', packet)
    if flags & ~0x0200 or not 1 <= count <= 16:
        return b''
    result, offset = [], 12
    try:
        for _ in range(count):
            labels, offset = labels_at(packet, offset)
            kind, cls = struct.unpack_from('!HH', packet, offset)
            offset += 4
            parts = [s.lower() for s in labels]
            service = len(parts) >= 3 and parts[-3] in SERVICES and parts[-2:] == [b'_tcp', b'local']
            host = len(parts) == 2 and parts[-1] == b'local' and not parts[0].startswith(b'_')
            if cls & 32767 == 1 and (service and kind in (12, 16, 33, 255) or host and kind in (1, 28, 255)):
                result.append(b''.join(bytes([len(s)]) + s for s in labels) + b'\0' + struct.pack('!HH', kind, 1))
    except (ValueError, struct.error):
        return b''
    return struct.pack('!5H', 0, len(result), 0, 0, 0) + b''.join(result) if result else b''


def in_namespace(fd):
    if ctypes.CDLL(None, use_errno=True).setns(fd, 0x40000000) != 0:
        raise OSError(ctypes.get_errno(), 'setns')


class BonjourRelay(threading.Thread):
    def __init__(self, namespace, interface, subnet, networks):
        super().__init__(name='awg-server-bonjour', daemon=True)
        self.namespace, self.interface, self.subnet, self.networks = namespace, interface, subnet, networks
        self.stop_event, self.ready = threading.Event(), threading.Event()
        self.error = None

    def open(self):
        self.start()
        if not self.ready.wait(4) or self.error or not self.is_alive():
            self.close()
            raise ValueError('Не удалось запустить Bonjour на интерфейсе VPN.')

    def close(self):
        self.stop_event.set()
        self.join(4)

    def run(self):
        try:
            with ExitStack() as stack:
                def udp():
                    return stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
                lanes = {}
                for name, local, prefix in self.networks:
                    lan = udp()
                    lan.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, name.encode()+b'\0')
                    lan.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local))
                    lan.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
                    lan.bind((local, REPLY_PORT))
                    lanes[lan] = ipaddress.IPv4Network(prefix)
                # Only this thread enters the VPN namespace. LAN sockets keep their original network.
                with open('/run/netns/'+self.namespace, 'rb', buffering=0) as ns:
                    in_namespace(ns.fileno())
                vpn = udp()
                vpn.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, self.interface.encode()+b'\0')
                vpn.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, 255)
                vpn.bind(('', 5353))
                member = struct.pack('=4s4si',socket.inet_aton(GROUP),b'\0'*4,socket.if_nametoindex(self.interface))
                vpn.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, member)
                self.ready.set()
                self.serve(vpn, lanes)
        except (OSError, ValueError) as error:
            self.error = type(error).__name__
        finally:
            self.ready.set()

    def serve(self, vpn, lanes):
        pending = {}
        while not self.stop_event.is_set():
            readable, _, _ = select.select([vpn, *lanes], [], [], .25)
            now = time.monotonic()
            pending = {key: value for key, value in pending.items() if value[0] > now}
            for sock in readable:
                try:
                    packet, source = sock.recvfrom(MAX_PACKET+1)
                    if not 12 <= len(packet) <= MAX_PACKET:
                        continue
                    txid = packet[:2]
                    if sock is vpn:
                        if ipaddress.IPv4Address(source[0]) not in self.subnet or len(pending) >= 128:
                            continue
                        if sum(entry[1][0] == source[0] for entry in pending.values()) >= 24:
                            continue
                        query = questions(packet)
                        if not query:
                            continue
                        token = secrets.token_bytes(2)
                        while token in pending:
                            token = secrets.token_bytes(2)
                        pending[token] = [now + 3, source, txid, 0]
                        for lan in lanes:
                            lan.sendto(token+query, (GROUP,5353))
                    else:
                        entry = pending.get(txid)
                        if (not entry or entry[3] >= 64 or source[1] != 5353 or not packet[2] & 128
                                or ipaddress.IPv4Address(source[0]) not in lanes[sock]):
                            continue
                        # Unicast to the requesting peer. A multicast destination has no unique AWG peer.
                        vpn.sendto(entry[2]+packet[2:], entry[1])
                        entry[3] += 1
                except OSError:
                    # Individual VLANs or peers may go away between polls.
                    continue
