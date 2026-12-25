#!/usr/bin/env python3
import concurrent.futures
import json
import logging
import os
import re
import socket
import subprocess
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LAB = os.getenv('LAB_NAME', 'iot-vlans')
PREFIX = f'clab-{LAB}-'
COMMUNITY = os.getenv('SNMP_COMMUNITY', 'iotlab_ro')
HTTP_HOST = os.getenv('DISCOVERY_HOST', '0.0.0.0')
HTTP_PORT = int(os.getenv('DISCOVERY_PORT', '8080'))
RELAY_HOST = os.getenv('RELAY_HOST', '0.0.0.0')
RELAY_PORT = int(os.getenv('RELAY_PORT', '1161'))
INTERVAL = max(5, int(os.getenv('DISCOVERY_INTERVAL', '30')))
ROLE = re.compile(os.getenv('NETWORK_NODE_REGEX',
    r'^(?:r\d+|router[\w-]*|sa\d+|sw[\w-]*|switch[\w-]*|fw\d+|firewall[\w-]*|ap\d+|access-point[\w-]*)$'), re.I)
MAGIC = b'CLB1'
UPTIME_OID = bytes.fromhex('2b 06 01 02 01 01 03 00')
LOG = logging.getLogger('discovery')
lock = threading.Lock()
state = {'lab': LAB, 'updated_at': None, 'count': 0, 'devices': [], 'error': 'initialisation'}
by_id = {}


def cmd(*args, timeout=8):
    return subprocess.run(args, text=True, capture_output=True,
                          timeout=timeout, check=False)


def tlv(tag, payload):
    size = len(payload)
    if size < 128:
        hdr = bytes([size])
    elif size <= 255:
        hdr = bytes([0x81, size])
    else:
        hdr = bytes([0x82, size >> 8, size & 255])
    return bytes([tag]) + hdr + payload


def snmp_get_uptime(req_id=29):
    varbind = tlv(0x30, tlv(0x06, UPTIME_OID) + tlv(0x05, b''))
    pdu = (tlv(0x02, bytes([req_id])) + tlv(0x02, b'\0') +
           tlv(0x02, b'\0') + tlv(0x30, varbind))
    return tlv(0x30, tlv(0x02, b'\x01') +
               tlv(0x04, COMMUNITY.encode('ascii')) + tlv(0xA0, pdu))


def parse_tlv(data, pos, limit):
    if pos + 2 > limit:
        raise ValueError('TLV incomplet')
    tag = data[pos]
    pos += 1
    length = data[pos]
    pos += 1
    if length & 0x80:
        n = length & 0x7f
        if n == 0 or n > 2 or pos + n > limit:
            raise ValueError('longueur BER invalide')
        length = int.from_bytes(data[pos:pos+n], 'big')
        pos += n
    end = pos + length
    if end > limit:
        raise ValueError('TLV tronqué')
    return tag, data[pos:end], end


def valid_snmp_uptime_reply(packet, req_id=29):
    try:
        tag, msg, end = parse_tlv(packet, 0, len(packet))
        if tag != 0x30 or end != len(packet):
            return False
        p = 0
        tag, ver, p = parse_tlv(msg, p, len(msg))
        if tag != 0x02 or int.from_bytes(ver, 'big') != 1:
            return False
        tag, com, p = parse_tlv(msg, p, len(msg))
        if tag != 0x04 or com != COMMUNITY.encode('ascii'):
            return False
        tag, pdu, p = parse_tlv(msg, p, len(msg))
        if tag != 0xA2:
            return False
        q = 0
        tag, rid, q = parse_tlv(pdu, q, len(pdu))
        if tag != 0x02 or int.from_bytes(rid, 'big') != req_id:
            return False
        tag, status, q = parse_tlv(pdu, q, len(pdu))
        if tag != 0x02 or int.from_bytes(status, 'big') != 0:
            return False
        tag, _err_index, q = parse_tlv(pdu, q, len(pdu))
        if tag != 0x02:
            return False
        tag, varlist, q = parse_tlv(pdu, q, len(pdu))
        if tag != 0x30:
            return False
        tag, varbind, _ = parse_tlv(varlist, 0, len(varlist))
        if tag != 0x30:
            return False
        tag, oid, j = parse_tlv(varbind, 0, len(varbind))
        if tag != 0x06 or oid != UPTIME_OID:
            return False
        tag, value, _ = parse_tlv(varbind, j, len(varbind))
        return tag == 0x43 and len(value) > 0
    except (ValueError, IndexError, UnicodeEncodeError):
        return False


def snmp_accessible(ip):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(1.2)
            s.sendto(snmp_get_uptime(), (ip, 161))
            data, origin = s.recvfrom(2048)
            return origin[0] == ip and valid_snmp_uptime_reply(data)
    except (OSError, UnicodeEncodeError):
        return False


def management_ip(info):
    networks = (info.get('NetworkSettings') or {}).get('Networks') or {}
    bridge = networks.get('bridge') or {}
    if bridge.get('IPAddress'):
        return bridge['IPAddress']
    ips = [n['IPAddress'] for n in networks.values() if n.get('IPAddress')]
    return ips[0] if len(ips) == 1 else None


def monitored_interfaces(container):
    """Interfaces de données: eth1, eth2... et sous-interfaces VLAN eth1.10.

    eth0 est réservé au réseau Docker de gestion. Les ifindex proviennent de
    Linux et doivent correspondre à ceux exposés par IF-MIB/Net-SNMP.
    """
    result = cmd('docker', 'exec', container, 'ip', '-j', 'link', 'show', timeout=5)
    if result.returncode != 0:
        LOG.warning('ip -j link show indisponible dans %s: %s',
                    container, result.stderr.strip())
        return []
    try:
        links = json.loads(result.stdout)
        interfaces = []
        for item in links:
            name = str(item.get('ifname', '')).split('@')[0]
            if not re.fullmatch(r'eth[1-9]\d*(?:\.\d{1,4})?', name):
                continue
            index = int(item.get('ifindex', 0))
            if index <= 0:
                continue
            interfaces.append({'name': name, 'if_index': index,
                               'role': 'vlan' if '.' in name else 'liaison'})
        # Classement stable, pour que l'ESP32 retrouve ses compteurs d'un cycle à l'autre.
        return sorted(interfaces, key=lambda x: (
            int(re.match(r'eth(\d+)', x['name']).group(1)),
            0 if '.' not in x['name'] else 1,
            int(x['name'].split('.')[1]) if '.' in x['name'] else 0))
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        LOG.warning('Impossible de parser les interfaces %s: %s', container, exc)
        return []


def inspect_device(info):
    container = info['Name'].lstrip('/')
    if not container.startswith(PREFIX):
        return None
    name = container[len(PREFIX):]
    if not ROLE.fullmatch(name):
        return None
    ip = management_ip(info)
    if not ip or not snmp_accessible(ip):
        return None
    interfaces = monitored_interfaces(container)
    preferred = next((x for x in interfaces if x['name'] == 'eth1.10'), None) if name == 'r1' else None
    if preferred is None:
        preferred = next((x for x in interfaces if x['name'] == 'eth1'), None)
    if preferred is None and interfaces:
        preferred = interfaces[0]
    return {'id': name, 'name': name, 'container': container,
            'management_ip': ip,
            'interfaces': interfaces,
            # Champs conservés uniquement pour les anciens clients de l'API.
            'if_name': preferred['name'] if preferred else None,
            'if_index': preferred['if_index'] if preferred else 0,
            'snmp_port': 161, 'snmp_status': 'reachable'}


def discover():
    result = cmd('docker', 'ps', '--format', '{{.Names}}', timeout=10)
    if result.returncode != 0:
        raise RuntimeError(f'docker ps: {result.stderr.strip()}')
    names = [n for n in result.stdout.splitlines()
             if n.startswith(PREFIX) and ROLE.fullmatch(n[len(PREFIX):])]
    if not names:
        return []
    inspection = cmd('docker', 'inspect', *names, timeout=15)
    if inspection.returncode != 0:
        raise RuntimeError(f'docker inspect: {inspection.stderr.strip()}')
    infos = json.loads(inspection.stdout)
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        entries = list(pool.map(inspect_device, infos))
    return sorted((x for x in entries if x is not None), key=lambda x: x['id'])


def discovery_loop():
    global by_id
    while True:
        try:
            devices = discover()
            snap = {'lab': LAB, 'updated_at': datetime.now(timezone.utc).isoformat(),
                    'count': len(devices), 'devices': devices, 'error': None}
            with lock:
                state.update(snap)
                by_id = {d['id']: d for d in devices}
            LOG.info('Agents SNMP: %d — %s', len(devices), ', '.join(by_id))
        except Exception as exc:
            LOG.exception('Erreur de découverte')
            with lock:
                state.update({'updated_at': datetime.now(timezone.utc).isoformat(),
                              'count': 0, 'devices': [], 'error': str(exc)})
                by_id = {}
        time.sleep(INTERVAL)


class APIHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split('?')[0] not in ('/api/equipements', '/health'):
            self.send_error(404)
            return
        with lock:
            snapshot = dict(state)
            snapshot['devices'] = list(state['devices'])
        healthy = snapshot['error'] is None and snapshot['updated_at'] is not None
        body = snapshot if self.path.split('?')[0] == '/api/equipements' else {
            'ok': healthy, 'updated_at': snapshot['updated_at'], 'error': snapshot['error']}
        raw = json.dumps(body, ensure_ascii=False).encode('utf-8')
        self.send_response(200 if healthy else 503)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def valid_snmp_get(data):
    """Refuser toute commande SNMP non-GET ou communauté différente."""
    try:
        tag, msg, end = parse_tlv(data, 0, len(data))
        if tag != 0x30 or end != len(data):
            return False
        p = 0
        tag, version, p = parse_tlv(msg, p, len(msg))
        if tag != 0x02 or int.from_bytes(version, 'big') != 1:
            return False
        tag, community, p = parse_tlv(msg, p, len(msg))
        if tag != 0x04 or community != COMMUNITY.encode('ascii'):
            return False
        tag, pdu, p = parse_tlv(msg, p, len(msg))
        return tag == 0xA0 and len(pdu) >= 11 and p == len(msg)
    except (ValueError, UnicodeEncodeError):
        return False


def relay_one(data, source, sock):
    # Format: b'CLB1' | len(id):1 | id ASCII | SNMP message
    if not data.startswith(MAGIC) or len(data) < 7:
        return
    n = data[4]
    if n == 0 or n > 64 or len(data) < 5 + n + 2:
        return
    try:
        device_id = data[5:5+n].decode('ascii')
    except UnicodeDecodeError:
        return
    snmp_packet = data[5+n:]
    # Autoriser uniquement les GET SNMP de notre communauté vers les appareils connus.
    if not valid_snmp_get(snmp_packet):
        return
    with lock:
        device = by_id.get(device_id)
    if not device:
        LOG.warning('ID non decouvert: %s', device_id)
        return
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as target:
            target.settimeout(1.5)
            target.sendto(snmp_packet, (device['management_ip'], 161))
            answer, origin = target.recvfrom(4096)
            if origin[0] != device['management_ip']:
                return
            sock.sendto(answer, source)
    except OSError as exc:
        LOG.debug('Echec relais SNMP %s: %s', device_id, exc)


def udp_relay_loop():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind((RELAY_HOST, RELAY_PORT))
        LOG.info('Relais SNMP dynamique UDP %s:%d', RELAY_HOST, RELAY_PORT)
        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
            while True:
                datagram, source = sock.recvfrom(4096)
                pool.submit(relay_one, datagram, source, sock)


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    threading.Thread(target=discovery_loop, daemon=True).start()
    threading.Thread(target=udp_relay_loop, daemon=True).start()
    httpd = ThreadingHTTPServer((HTTP_HOST, HTTP_PORT), APIHandler)
    LOG.info('API HTTP: http://%s:%d/api/equipements', HTTP_HOST, HTTP_PORT)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        LOG.info('Arrêt')
    finally:
        httpd.server_close()
