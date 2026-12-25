#!/usr/bin/env python3
import concurrent.futures
import json
import logging
import os
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from awscrt import mqtt
from awsiot import mqtt_connection_builder

API = os.getenv(
    'DISCOVERY_URL',
    'http://127.0.0.1:8080/api/equipements'
)

INTERVAL = 30
CYCLE_START_TOLERANCE = 3

OUTPUT = Path(
    os.getenv('ICMP_OUTPUT', 'mesures_icmp.jsonl')
)

MQTT_ENABLED = os.getenv('MQTT_ENABLED', '1') == '1'
MQTT_CLIENT_ID = 'netsentinel-icmp'
SECRETS = Path.home() / '.netsentinel'
LOG = logging.getLogger('icmp-mqtt')


class AWSPublisher:
    """Un unique client mTLS pour tous les équipements."""

    def __init__(self):
        self.connection = None

    def connect(self):
        if self.connection is not None:
            return True

        try:
            endpoint = os.getenv('AWS_IOT_ENDPOINT')

            if not endpoint:
                endpoint = (
                    SECRETS / 'endpoint.txt'
                ).read_text(encoding='utf-8').strip()

            if not endpoint or '://' in endpoint or '/' in endpoint:
                raise ValueError(
                    'Endpoint invalide '
                    '(utiliser seulement le nom DNS AWS IoT)'
                )

            cert = SECRETS / 'certs/icmp/device.pem.crt'
            key = SECRETS / 'certs/icmp/private.pem.key'
            ca = SECRETS / 'certs/AmazonRootCA1.pem'

            for path in (cert, key, ca):
                if not path.is_file():
                    raise FileNotFoundError(
                        f'Fichier TLS manquant : {path}'
                    )

            connection = mqtt_connection_builder.mtls_from_path(
                endpoint=endpoint,
                port=8883,
                cert_filepath=str(cert),
                pri_key_filepath=str(key),
                ca_filepath=str(ca),
                client_id=MQTT_CLIENT_ID,
                clean_session=True,
                keep_alive_secs=30,
            )

            connection.connect().result(timeout=20)
            self.connection = connection

            LOG.info(
                'MQTT/TLS connecté : %s:8883 (client %s)',
                endpoint,
                MQTT_CLIENT_ID
            )

            return True

        except Exception as exc:
            LOG.error(
                'Connexion MQTT impossible : %s. '
                'Mesures locales conservées.',
                exc
            )

            self.connection = None
            return False

    def publish(self, item):
        """Confirme la publication avec PUBACK (QoS 1)."""

        if self.connection is None:
            return False

        topic = f"netsentinel/icmp/{item['device_id']}"

        message = {
            'schema': 'netsentinel.icmp.v1',
            'source': 'collecteur_python',
            **item
        }

        try:
            future, packet_id = self.connection.publish(
                topic=topic,
                payload=json.dumps(
                    message,
                    ensure_ascii=False
                ),
                qos=mqtt.QoS.AT_LEAST_ONCE,
            )

            future.result(timeout=15)

            LOG.info(
                'PUBACK : %s (packet_id=%s)',
                topic,
                packet_id
            )

            return True

        except Exception as exc:
            LOG.error(
                'Échec de publication %s : %s',
                topic,
                exc
            )

            self.close()
            return False

    def close(self):
        if self.connection is None:
            return

        try:
            self.connection.disconnect().result(timeout=5)

        except Exception:
            pass

        finally:
            self.connection = None


def inventory():
    """Récupérer l'inventaire des équipements réseau."""

    with urlopen(API, timeout=5) as response:
        data = json.load(response)

    if data.get('error'):
        raise RuntimeError(data['error'])

    return data.get('devices', [])


def measure(device):
    """Collecter les métriques ICMP d'un équipement."""

    ip = device['management_ip']
    name = device['id']
    start = time.monotonic()

    cmd = [
        'ping',
        '-n',
        '-c', '4',
        '-i', '0.3',
        '-W', '1',
        ip
    ]

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=8
        )

        output = proc.stdout + '\n' + proc.stderr

        found = re.search(
            r'(\d+)\s+packets transmitted,\s*(\d+)\s+(?:packets )?received',
            output
        )

        if found:
            sent, recv = map(int, found.groups())
        else:
            sent, recv = 4, 0

        samples = [
            float(v)
            for v in re.findall(
                r'time[=<]\s*([\d.]+)\s*ms',
                output
            )
        ]

        jitter = (
            mean(
                abs(samples[i] - samples[i - 1])
                for i in range(1, len(samples))
            )
            if len(samples) >= 2
            else None
        )

        result = {
            'timestamp': datetime.now(timezone.utc).isoformat(),

            'device_id': name,
            'ip': ip,

            'sent': sent,
            'received': recv,

            'packet_loss_pct': (
                round(100.0 * (sent - recv) / sent, 2)
                if sent else None
            ),

            'latency_avg_ms': (
                round(mean(samples), 3)
                if samples else None
            ),

            'latency_min_ms': (
                round(min(samples), 3)
                if samples else None
            ),

            'latency_max_ms': (
                round(max(samples), 3)
                if samples else None
            ),

            'rtt_variation_ms': (
                round(jitter, 3)
                if jitter is not None else None
            ),

            'duration_s': round(
                time.monotonic() - start,
                2
            ),

            'error': None if found else output[-250:]
        }

    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:

        result = {
            'timestamp': datetime.now(timezone.utc).isoformat(),
            'device_id': name,
            'ip': ip,
            'sent': 4,
            'received': 0,
            'packet_loss_pct': None,
            'latency_avg_ms': None,
            'latency_min_ms': None,
            'latency_max_ms': None,
            'rtt_variation_ms': None,
            'error': str(exc)
        }

    return result


def wait_next_cycle(last_cycle):
    """Attendre le début du prochain cycle UTC de 30 secondes."""

    while True:

        now = time.time()

        # Calcul de l'identifiant du cycle actuel.
        cycle_id = int(now) // INTERVAL

        # Vérifier que nous sommes au début d'un nouveau cycle.
        if (
            cycle_id > last_cycle
            and now - cycle_id * INTERVAL < CYCLE_START_TOLERANCE
        ):
            return cycle_id

        # Calculer le début du prochain cycle.
        next_boundary = (
            max(cycle_id, last_cycle) + 1
        ) * INTERVAL

        time.sleep(
            min(
                1.0,
                max(0.05, next_boundary - now)
            )
        )


def main():

    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s %(levelname)s %(message)s'
    )

    LOG.info(
        'API=%s | période=%ss | JSONL=%s | MQTT=%s',
        API,
        INTERVAL,
        OUTPUT,
        'activé' if MQTT_ENABLED else 'désactivé'
    )

    publisher = AWSPublisher() if MQTT_ENABLED else None

    try:

        with concurrent.futures.ThreadPoolExecutor(
            max_workers=12
        ) as pool:

            # Identifier le cycle actuel afin de commencer
            # la collecte au début du prochain cycle.
            last_cycle = int(time.time()) // INTERVAL

            while True:

                # Attendre le début du prochain cycle.
                cycle_id = wait_next_cycle(last_cycle)

                # Vérifier si certains cycles ont été manqués.
                if cycle_id > last_cycle + 1:

                    LOG.warning(
                        '%s cycle(s) manque(s)',
                        cycle_id - last_cycle - 1
                    )

                last_cycle = cycle_id

                started = time.monotonic()

                LOG.info(
                    'cycle_id=%s',
                    cycle_id
                )

                try:

                    # Récupérer l'inventaire des équipements.
                    devices = inventory()

                    if not devices:
                        LOG.warning(
                            'Inventaire vide : '
                            'aucun équipement à superviser'
                        )

                    # Collecter les métriques ICMP en parallèle.
                    results = list(
                        pool.map(measure, devices)
                    )

                    # Associer le même identifiant de cycle
                    # à toutes les observations collectées.
                    for item in results:
                        item['cycle_id'] = cycle_id

                    # Sauvegarder localement les observations.
                    with OUTPUT.open(
                        'a',
                        encoding='utf-8'
                    ) as stream:

                        for item in results:

                            line = json.dumps(
                                item,
                                ensure_ascii=False
                            )

                            print(line, flush=True)

                            stream.write(
                                line + '\n'
                            )

                    LOG.info(
                        '%s équipement(s) mesuré(s) et sauvegardé(s)',
                        len(results)
                    )

                    # Transmettre les observations vers AWS IoT Core.
                    if (
                        publisher
                        and results
                        and publisher.connect()
                    ):

                        for item in results:

                            if not publisher.publish(item):
                                break

                except (
                    HTTPError,
                    URLError,
                    TimeoutError,
                    RuntimeError,
                    ValueError,
                    OSError
                ) as exc:

                    LOG.error(
                        'Cycle ICMP : %s',
                        exc
                    )

                # Vérifier la durée totale du cycle.
                elapsed = time.monotonic() - started

                if elapsed >= INTERVAL:

                    LOG.warning(
                        'Cycle %s : duree %.1fs >= %ss',
                        cycle_id,
                        elapsed,
                        INTERVAL
                    )

    finally:

        if publisher:
            publisher.close()


if __name__ == '__main__':

    try:
        main()

    except KeyboardInterrupt:
        print('\nArrêt du collecteur ICMP/MQTT.')