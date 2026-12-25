#include <WiFi.h>
#include <WiFiUdp.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <time.h>
#include "aws_iot_secrets.h"
#include <ArduinoJson.h>
#include <vector>
#include <stdint.h>
#include <string.h>
#include <math.h>


const char* WSL_IP = "172.19.163.188";
const char* WIFI_SSID = "Wokwi-GUEST";
const char* COMMUNITY = "iotlab_ro";

const uint16_t HTTP_PORT = 8080;
const uint16_t RELAY_PORT = 1161;
const uint16_t ESP32_UDP_PORT = 12345;

// Synchronisation des cycles de collecte
const uint32_t CYCLE_SECONDS = 30;
const uint32_t CYCLE_MS = CYCLE_SECONDS * 1000;
const uint32_t CYCLE_START_TOLERANCE_S = 3;

const uint32_t SNMP_TIMEOUT_MS = 2000;

const size_t MAX_DEVICES = 32;
const size_t MAX_INTERFACES = 128;


WiFiUDP udp;
WiFiClientSecure secureClient;
PubSubClient mqttClient(secureClient);

IPAddress relayIP;

uint8_t nextRequestId = 1;

// Identifiant du dernier cycle exécuté
uint64_t lastCycleId = 0;


// STRUCTURES DES EQUIPEMENTS ET DES INTERFACES
struct Interface {
  String name;
  String role;

  uint32_t index = 0;

  uint64_t lastRx = 0;
  uint64_t lastTx = 0;

  uint32_t lastSampleMs = 0;

  bool hasPrevious = false;

  uint32_t capacityMbps = 0;
  bool checkedSpeed = false;
};


struct Device {
  String id;
  String managementIp;

  std::vector<Interface> interfaces;

  uint64_t lastUptime = 0;
  bool hasUptime = false;
};


std::vector<Device> devices;


// RECUPERATION DE L'INVENTAIRE RESEAU
bool refreshInventory() {

  WiFiClient client;
  HTTPClient http;

  String url =
      String("http://") +
      WSL_IP +
      ":" +
      String(HTTP_PORT) +
      "/api/equipements";

  http.setConnectTimeout(4000);
  http.setTimeout(4000);

  if (!http.begin(client, url)) {
    Serial.println(
        "[HTTP] Impossible d'initialiser le client"
    );

    return false;
  }

  int status = http.GET();

  if (status != 200) {

    Serial.printf(
        "[HTTP] Inventaire indisponible, code=%d\n",
        status
    );

    http.end();

    return false;
  }

  String raw = http.getString();

  http.end();

  JsonDocument doc;

  DeserializationError error =
      deserializeJson(doc, raw);

  if (error) {

    Serial.printf(
        "[JSON] Erreur: %s\n",
        error.c_str()
    );

    return false;
  }

  JsonArray arr = doc["devices"].as<JsonArray>();

  if (arr.isNull()) {

    Serial.println(
        "[JSON] Champ devices[] manquant"
    );

    return false;
  }

  std::vector<Device> fresh;

  size_t totalInterfaces = 0;

  bool legacyApi = false;

  for (JsonObject obj : arr) {

    if (fresh.size() >= MAX_DEVICES) {

      Serial.println(
          "[MEMOIRE] Limite d'equipements atteinte"
      );

      break;
    }

    const char* id =
        obj["id"].as<const char*>();

    const char* ip =
        obj["management_ip"].as<const char*>();

    if (
        !id ||
        !ip ||
        strlen(id) == 0 ||
        strlen(id) > 64
    ) {
      continue;
    }

    Device d;

    d.id = id;
    d.managementIp = ip;

    const Device* previous = nullptr;

    // Recuperer les anciennes informations de l'equipement.
    for (const Device& old : devices) {

      if (
          old.id == d.id &&
          old.managementIp == d.managementIp
      ) {

        previous = &old;

        d.lastUptime = old.lastUptime;
        d.hasUptime = old.hasUptime;

        break;
      }
    }

    JsonArray interfaces =
        obj["interfaces"].as<JsonArray>();

    if (interfaces.isNull()) {

      // Compatibilite avec l'ancienne version de l'API.
      legacyApi = true;

      const char* oldName =
          obj["if_name"].as<const char*>();

      uint32_t oldIndex =
          obj["if_index"] | 0;

      if (oldName && oldIndex > 0) {

        Interface itf;

        itf.name = oldName;

        itf.role =
            itf.name.indexOf('.') >= 0
            ? "vlan"
            : "liaison";

        itf.index = oldIndex;

        d.interfaces.push_back(itf);

        ++totalInterfaces;
      }

    } else {

      for (JsonObject itfJson : interfaces) {

        if (totalInterfaces >= MAX_INTERFACES) {

          Serial.println(
              "[MEMOIRE] Limite d'interfaces atteinte"
          );

          break;
        }

        const char* name =
            itfJson["name"].as<const char*>();

        uint32_t index =
            itfJson["if_index"] | 0;

        if (!name || index == 0) {
          continue;
        }

        // Exclure l'interface de gestion eth0.
        if (
            strncmp(name, "eth", 3) != 0 ||
            strncmp(name, "eth0", 4) == 0
        ) {
          continue;
        }

        Interface itf;

        itf.name = name;
        itf.index = index;

        const char* role =
            itfJson["role"].as<const char*>();

        itf.role =
            role
            ? String(role)
            : (
                itf.name.indexOf('.') >= 0
                ? "vlan"
                : "liaison"
              );

        // Conserver les compteurs du cycle precedent.
        if (previous) {

          for (
              const Interface& old :
              previous->interfaces
          ) {

            if (
                old.name == itf.name &&
                old.index == itf.index
            ) {

              itf.lastRx = old.lastRx;
              itf.lastTx = old.lastTx;

              itf.lastSampleMs =
                  old.lastSampleMs;

              itf.hasPrevious =
                  old.hasPrevious;

              itf.capacityMbps =
                  old.capacityMbps;

              itf.checkedSpeed =
                  old.checkedSpeed;

              break;
            }
          }
        }

        d.interfaces.push_back(itf);

        ++totalInterfaces;
      }
    }

    fresh.push_back(d);
  }

  devices.swap(fresh);

  Serial.printf(
      "[API] %u equipements, "
      "%u interfaces de donnees\n",
      (unsigned)devices.size(),
      (unsigned)totalInterfaces
  );

  if (legacyApi) {

    Serial.println(
        "[IMPORTANT] Ancienne API detectee : "
        "une seule interface/equipement !"
    );

    Serial.println(
        "[IMPORTANT] Installer "
        "decouverte_snmp_multi_interfaces.py."
    );
  }

  return true;
}



size_t encodeOid(
    uint8_t metric,
    uint32_t ifIndex,
    uint8_t out[24]
) {

  const uint8_t uptime[] = {
      0x2B, 0x06, 0x01, 0x02,
      0x01, 0x01, 0x03, 0x00
  };

  const uint8_t ifx[] = {
      0x2B, 0x06, 0x01, 0x02,
      0x01, 0x1F, 0x01, 0x01, 0x01
  };

  const uint8_t ucd[] = {
      0x2B, 0x06, 0x01, 0x04,
      0x01, 0x8F, 0x65
  };

  if (metric == 0) {

    memcpy(out, uptime, sizeof(uptime));

    return sizeof(uptime);
  }

  if (
      metric == 3 ||
      metric == 4 ||
      metric == 5
  ) {

    memcpy(out, ucd, sizeof(ucd));

    size_t n = sizeof(ucd);

    if (metric == 3) {
      out[n++] = 11;
      out[n++] = 11;
    }

    if (metric == 4) {
      out[n++] = 4;
      out[n++] = 5;
    }

    if (metric == 5) {
      out[n++] = 4;
      out[n++] = 6;
    }

    out[n++] = 0;

    return n;
  }

  memcpy(out, ifx, sizeof(ifx));

  size_t n = sizeof(ifx);

  out[n++] =
      metric == 1
      ? 6
      : (metric == 2 ? 10 : 15);

  uint8_t encoded[5];

  size_t count = 0;

  do {

    encoded[count++] =
        (uint8_t)(ifIndex & 0x7F);

    ifIndex >>= 7;

  } while (
      ifIndex &&
      count < sizeof(encoded)
  );

  while (count > 0) {

    uint8_t digit = encoded[--count];

    out[n++] =
        digit | (count ? 0x80 : 0);
  }

  return n;
}


// CONSTRUCTION D'UNE REQUETE SNMP GET
size_t buildGet(
    uint8_t packet[128],
    const uint8_t* oid,
    size_t oidLen,
    uint8_t requestId
) {

  size_t communityLen =
      strlen(COMMUNITY);

  size_t varbindLen =
      oidLen + 4;

  size_t varlistLen =
      varbindLen + 2;

  size_t pduLen =
      9 + 2 + varlistLen;

  size_t messageLen =
      3 + 2 + communityLen + 2 + pduLen;

  if (
      messageLen >= 128 ||
      communityLen >= 128 ||
      oidLen >= 128
  ) {

    return 0;
  }

  size_t n = 0;

  packet[n++] = 0x30;
  packet[n++] = (uint8_t)messageLen;

  // Version SNMPv2c.
  packet[n++] = 0x02;
  packet[n++] = 1;
  packet[n++] = 1;

  packet[n++] = 0x04;
  packet[n++] = (uint8_t)communityLen;

  memcpy(
      packet + n,
      COMMUNITY,
      communityLen
  );

  n += communityLen;

  // SNMP GET.
  packet[n++] = 0xA0;
  packet[n++] = (uint8_t)pduLen;

  packet[n++] = 0x02;
  packet[n++] = 1;
  packet[n++] = requestId;

  packet[n++] = 0x02;
  packet[n++] = 1;
  packet[n++] = 0;

  packet[n++] = 0x02;
  packet[n++] = 1;
  packet[n++] = 0;

  packet[n++] = 0x30;
  packet[n++] = (uint8_t)varlistLen;

  packet[n++] = 0x30;
  packet[n++] = (uint8_t)varbindLen;

  packet[n++] = 0x06;
  packet[n++] = (uint8_t)oidLen;

  memcpy(packet + n, oid, oidLen);

  n += oidLen;

  packet[n++] = 0x05;
  packet[n++] = 0;

  return n;
}


// ============================================================
// DECODAGE ASN.1 BER
// ============================================================

bool readTlv(
    const uint8_t* data,
    size_t limit,
    size_t& pos,
    uint8_t& tag,
    size_t& begin,
    size_t& len
) {

  if (pos + 2 > limit) {
    return false;
  }

  tag = data[pos++];

  uint8_t first = data[pos++];

  if ((first & 0x80) == 0) {

    len = first;

  } else {

    uint8_t count = first & 0x7F;

    if (
        count == 0 ||
        count > 2 ||
        pos + count > limit
    ) {

      return false;
    }

    len = 0;

    while (count--) {

      len = (len << 8) | data[pos++];
    }
  }

  if (len > limit - pos) {
    return false;
  }

  begin = pos;

  pos += len;

  return true;
}


uint64_t decodeUnsigned(
    const uint8_t* data,
    size_t len
) {

  uint64_t value = 0;

  for (size_t i = 0; i < len; ++i) {

    value = (value << 8) | data[i];
  }

  return value;
}


// ============================================================
// ANALYSE D'UNE REPONSE SNMP
// ============================================================

bool parseReply(
    const uint8_t* data,
    size_t length,
    const uint8_t* expectedOid,
    size_t expectedOidLen,
    uint8_t expectedRequestId,
    uint8_t expectedValueTag,
    uint64_t& result
) {

  size_t p = 0;
  size_t begin = 0;
  size_t len = 0;

  uint8_t tag = 0;

  if (
      !readTlv(data, length, p, tag, begin, len) ||
      tag != 0x30 ||
      p != length
  ) {

    return false;
  }

  size_t messageEnd = begin + len;

  p = begin;

  if (
      !readTlv(data, messageEnd, p, tag, begin, len) ||
      tag != 2 ||
      decodeUnsigned(data + begin, len) != 1
  ) {

    return false;
  }

  if (
      !readTlv(data, messageEnd, p, tag, begin, len) ||
      tag != 4 ||
      len != strlen(COMMUNITY) ||
      memcmp(data + begin, COMMUNITY, len)
  ) {

    return false;
  }

  if (
      !readTlv(data, messageEnd, p, tag, begin, len) ||
      tag != 0xA2
  ) {

    return false;
  }

  size_t pduEnd = begin + len;

  p = begin;

  if (
      !readTlv(data, pduEnd, p, tag, begin, len) ||
      tag != 2 ||
      decodeUnsigned(data + begin, len) !=
      expectedRequestId
  ) {

    return false;
  }

  if (
      !readTlv(data, pduEnd, p, tag, begin, len) ||
      tag != 2 ||
      decodeUnsigned(data + begin, len) != 0
  ) {

    return false;
  }

  if (
      !readTlv(data, pduEnd, p, tag, begin, len) ||
      tag != 2
  ) {

    return false;
  }

  if (
      !readTlv(data, pduEnd, p, tag, begin, len) ||
      tag != 0x30
  ) {

    return false;
  }

  size_t listEnd = begin + len;

  p = begin;

  if (
      !readTlv(data, listEnd, p, tag, begin, len) ||
      tag != 0x30
  ) {

    return false;
  }

  size_t varbindEnd = begin + len;

  p = begin;

  if (
      !readTlv(data, varbindEnd, p, tag, begin, len) ||
      tag != 0x06 ||
      len != expectedOidLen ||
      memcmp(data + begin, expectedOid, len)
  ) {

    return false;
  }

  if (
      !readTlv(data, varbindEnd, p, tag, begin, len) ||
      tag != expectedValueTag ||
      len < 1 ||
      len > 9
  ) {

    return false;
  }

  // Un Counter64 peut contenir un octet 0x00 initial.
  if (len == 9) {

    if (data[begin] != 0) {
      return false;
    }

    ++begin;
    --len;
  }

  result = decodeUnsigned(data + begin, len);

  return true;
}


// ENVOI D'UNE REQUETE SNMP VIA LE RELAIS UDP
bool snmpGet(
    const String& deviceId,
    uint32_t ifIndex,
    uint8_t metric,
    uint64_t& result
) {

  uint8_t oid[24];
  uint8_t packet[128];
  uint8_t reply[512];

  size_t oidLen =
      encodeOid(metric, ifIndex, oid);

  uint8_t requestId = nextRequestId++;

  if (
      nextRequestId > 127 ||
      nextRequestId == 0
  ) {

    nextRequestId = 1;
  }

  size_t packetLen =
      buildGet(packet, oid, oidLen, requestId);

  if (
      !packetLen ||
      deviceId.isEmpty() ||
      deviceId.length() > 64
  ) {

    return false;
  }

  // Eliminer les anciennes reponses retardataires.
  int waiting;

  while ((waiting = udp.parsePacket()) > 0) {

    while (udp.available()) {
      udp.read();
    }
  }

  if (!udp.beginPacket(relayIP, RELAY_PORT)) {
    return false;
  }

  udp.write((const uint8_t*)"CLB1", 4);

  udp.write((uint8_t)deviceId.length());

  udp.write(
      (const uint8_t*)deviceId.c_str(),
      deviceId.length()
  );

  udp.write(packet, packetLen);

  if (!udp.endPacket()) {
    return false;
  }

  uint8_t expectedTag =
      metric == 0
      ? 0x43
      : (
          metric == 1 || metric == 2
          ? 0x46
          : (metric == 6 ? 0x42 : 0x02)
        );

  uint32_t started = millis();

  while (
      (uint32_t)(millis() - started) <
      SNMP_TIMEOUT_MS
  ) {

    if (mqttClient.connected()) {
      mqttClient.loop();
    }

    int n = udp.parsePacket();

    if (n > 0) {

      IPAddress origin = udp.remoteIP();

      uint16_t port = udp.remotePort();

      if (n > (int)sizeof(reply)) {

        while (udp.available()) {
          udp.read();
        }

        continue;
      }

      int nr = udp.read(reply, n);

      if (
          nr > 0 &&
          origin == relayIP &&
          port == RELAY_PORT &&
          parseReply(
              reply,
              (size_t)nr,
              oid,
              oidLen,
              requestId,
              expectedTag,
              result
          )
      ) {

        return true;
      }
    }

    delay(3);
  }

  return false;
}


// ============================================================
// CONFIGURATION MQTT/TLS
// ============================================================

void setupMqtt() {

  secureClient.setCACert(AWS_ROOT_CA);

  secureClient.setCertificate(AWS_DEVICE_CERT);

  secureClient.setPrivateKey(AWS_PRIVATE_KEY);

  mqttClient.setServer(
      AWS_IOT_ENDPOINT,
      8883
  );

  if (!mqttClient.setBufferSize(8192)) {

    Serial.println(
        "[MQTT] ERREUR : allocation "
        "du buffer MQTT (8192 octets)."
    );
  }

  mqttClient.setKeepAlive(120);

  mqttClient.setSocketTimeout(15);
}


// ============================================================
// CONNEXION A AWS IOT CORE
// ============================================================

bool ensureMqttConnected() {

  if (mqttClient.connected()) {
    return true;
  }

  static uint32_t lastAttempt = 0;

  uint32_t nowMs = millis();

  if (
      lastAttempt != 0 &&
      (uint32_t)(nowMs - lastAttempt) < 5000
  ) {

    return false;
  }

  lastAttempt = nowMs;

  if (time(nullptr) < 1700000000) {

    Serial.println(
        "[MQTT] Horloge NTP non synchronisee, "
        "TLS non disponible."
    );

    return false;
  }

  Serial.printf(
      "[MQTT] Connexion AWS IoT %s:8883 ...\n",
      AWS_IOT_ENDPOINT
  );

  if (!mqttClient.connect(AWS_IOT_CLIENT_ID)) {

    Serial.printf(
        "[MQTT] Echec CONNECT, etat=%d\n",
        mqttClient.state()
    );

    return false;
  }

  Serial.println(
      "[MQTT] Connecte via TLS/X.509 !"
  );

  return true;
}


// ============================================================
// PUBLICATION DES MESURES VERS AWS IOT CORE
// ============================================================

void publishDevice(
    Device& device,
    JsonDocument& data
) {

  if (!ensureMqttConnected()) {

    Serial.println(
        "[MQTT] Publication non effectuee "
        "(collecte SNMP conservee)."
    );

    return;
  }

  String payload;

  serializeJson(data, payload);

  String topic =
      String("netsentinel/snmp/") + device.id;

  if (payload.length() > 7900) {

    Serial.println(
        "[MQTT] JSON trop grand pour le buffer MQTT; "
        "aucune publication."
    );

    return;
  }

  bool published =
      mqttClient.publish(
          topic.c_str(),
          payload.c_str()
      );

  Serial.printf(
      "[MQTT] %s topic=%s, %u octets (QoS 0)\n",
      published ? "PUBLIE" : "ECHEC",
      topic.c_str(),
      (unsigned)payload.length()
  );
}


// ============================================================
// COLLECTE DES METRIQUES D'UNE INTERFACE
// ============================================================

void pollInterface(
    Device& device,
    Interface& itf,
    JsonArray outInterfaces
) {

  JsonObject out =
      outInterfaces.add<JsonObject>();

  out["name"] = itf.name;
  out["role"] = itf.role;
  out["if_index"] = itf.index;

  uint64_t rx = 0;
  uint64_t tx = 0;

  bool rxOk =
      snmpGet(device.id, itf.index, 1, rx);

  bool txOk =
      snmpGet(device.id, itf.index, 2, tx);

  if (!rxOk || !txOk) {

    Serial.printf(
        "  [SNMP] %s: compteurs ifHC absents, "
        "erreur ou delai depasse\n",
        itf.name.c_str()
    );

    itf.hasPrevious = false;

    out["status"] = "snmp_unavailable";

    return;
  }

  out["rx_counter_octets"] = rx;
  out["tx_counter_octets"] = tx;

  // Recuperation de la capacite de l'interface.
  if (!itf.checkedSpeed) {

    uint64_t value = 0;

    if (
        snmpGet(
            device.id,
            itf.index,
            6,
            value
        ) &&
        value > 0 &&
        value < 1000000
    ) {

      itf.capacityMbps = (uint32_t)value;
      itf.checkedSpeed = true;
    }
  }

  if (itf.capacityMbps > 0) {

    out["capacity_mbps"] =
        itf.capacityMbps;
  }

  uint32_t now = millis();

  // Premiere collecte des compteurs.
  if (!itf.hasPrevious) {

    out["status"] = "baseline";

    Serial.printf(
        "  %s (%s, ifIndex=%lu): "
        "premiere mesure RX=%llu TX=%llu\n",
        itf.name.c_str(),
        itf.role.c_str(),
        (unsigned long)itf.index,
        (unsigned long long)rx,
        (unsigned long long)tx
    );

  // Detection d'une reinitialisation des compteurs.
  } else if (
      rx < itf.lastRx ||
      tx < itf.lastTx
  ) {

    out["status"] = "counter_reset";

    Serial.printf(
        "  %s: compteur reinitialise, "
        "nouveau point de depart\n",
        itf.name.c_str()
    );

  } else {

    double dt =
        (double)(uint32_t)(
            now - itf.lastSampleMs
        ) / 1000.0;

    if (dt > 0) {

      out["status"] = "ok";
      out["interval_s"] = dt;

      // Volumes de trafic en Mo decimaux.
      double rxMb =
          (double)(rx - itf.lastRx) / 1000000.0;

      double txMb =
          (double)(tx - itf.lastTx) / 1000000.0;

      // Debits en Mbit/s.
      double rxMbps = rxMb * 8.0 / dt;

      double txMbps = txMb * 8.0 / dt;

      out["traffic_in_mb"] = rxMb;
      out["traffic_out_mb"] = txMb;

      out["throughput_in_mbps"] = rxMbps;
      out["throughput_out_mbps"] = txMbps;

      Serial.printf(
          "  %s [%s] ifIndex=%lu | intervalle %.2fs\n",
          itf.name.c_str(),
          itf.role.c_str(),
          (unsigned long)itf.index,
          dt
      );

      Serial.printf(
          "    RX %.5f Mo (%.5f Mbit/s), "
          "TX %.5f Mo (%.5f Mbit/s)\n",
          rxMb,
          rxMbps,
          txMb,
          txMbps
      );

      // Calcul des taux d'utilisation.
      if (itf.capacityMbps > 0) {

        double uRx =
            rxMbps * 100.0 / itf.capacityMbps;

        double uTx =
            txMbps * 100.0 / itf.capacityMbps;

        // Liaison supposee full-duplex.
        double uMax = fmax(uRx, uTx);

        out["utilization_in_pct"] = uRx;

        out["utilization_out_pct"] = uTx;

        out["utilization_max_pct"] = uMax;

        Serial.printf(
            "    Capacite de reference SNMP=%lu Mbit/s "
            "| U_RX=%.3f%% U_TX=%.3f%% U_MAX=%.3f%%\n",
            (unsigned long)itf.capacityMbps,
            uRx,
            uTx,
            uMax
        );

        if (itf.role == "vlan") {

          Serial.println(
              "    Note: VLAN = sous-interface, "
              "pourcentage indicatif seulement."
          );
        }

      } else {

        Serial.println(
            "    Utilisation: N/A "
            "(ifHighSpeed absent ou nul)."
        );
      }
    }
  }

  // Memorisation des compteurs pour le prochain cycle.
  itf.lastRx = rx;

  itf.lastTx = tx;

  itf.lastSampleMs = now;

  itf.hasPrevious = true;
}


// ============================================================
// COLLECTE DES METRIQUES D'UN EQUIPEMENT
// ============================================================

void pollDevice(
    Device& device,
    uint64_t cycleId
) {

  Serial.printf(
      "\n========== %s (%s), %u interfaces ==========\n",
      device.id.c_str(),
      device.managementIp.c_str(),
      (unsigned)device.interfaces.size()
  );

  JsonDocument telemetry;

  telemetry["schema"] = "netsentinel.snmp.v1";

  telemetry["source"] = "esp32_wokwi";

  telemetry["device_id"] = device.id;

  telemetry["management_ip"] =
      device.managementIp;

  // Timestamp reel de l'observation.
  telemetry["timestamp_epoch"] =
      (uint64_t)time(nullptr);

  // Identifiant commun du cycle de collecte.
  telemetry["cycle_id"] = cycleId;

  JsonArray outInterfaces =
      telemetry["interfaces"].to<JsonArray>();

  // ==========================================================
  // Collecte de l'uptime
  // ==========================================================

  uint64_t uptime = 0;

  if (!snmpGet(device.id, 0, 0, uptime)) {

    Serial.println(
        "[SNMP] Agent indisponible : verifier "
        "reseau, relais UDP et snmpd."
    );

    for (
        Interface& itf : device.interfaces
    ) {

      itf.hasPrevious = false;
    }

    return;
  }

  // Detection d'une diminution de l'uptime.
  if (
      device.hasUptime &&
      uptime < device.lastUptime
  ) {

    Serial.println(
        "[SNMP] Redemarrage detecte : "
        "reinitialisation des deltas."
    );

    for (
        Interface& itf : device.interfaces
    ) {

      itf.hasPrevious = false;
    }
  }

  device.lastUptime = uptime;

  device.hasUptime = true;

  Serial.printf(
      "Uptime SNMP: %.1f secondes\n",
      (double)uptime / 100.0
  );

  telemetry["uptime_s"] =
      (double)uptime / 100.0;


  // ==========================================================
  // Collecte du CPU et de la RAM
  // ==========================================================

  uint64_t idle = 0;

  uint64_t totalRam = 0;

  uint64_t freeRam = 0;

  // CPU.
  if (
      snmpGet(device.id, 0, 3, idle) &&
      idle <= 100
  ) {

    double cpuPct =
        100.0 - (double)idle;

    Serial.printf(
        "CPU estime SNMP : %.1f%%\n",
        cpuPct
    );

    telemetry["cpu_pct"] = cpuPct;
  }

  // RAM.
  if (
      snmpGet(device.id, 0, 4, totalRam) &&
      snmpGet(device.id, 0, 5, freeRam) &&
      totalRam > 0
  ) {

    double ramPct =
        100.0 * (
            1.0 -
            (double)freeRam / (double)totalRam
        );

    Serial.printf(
        "RAM estimee SNMP : %.1f%%\n",
        ramPct
    );

    telemetry["ram_pct"] = ramPct;
  }


  // ==========================================================
  // Collecte des interfaces de l'equipement
  // ==========================================================

  for (
      Interface& itf : device.interfaces
  ) {

    pollInterface(
        device,
        itf,
        outInterfaces
    );

    if (mqttClient.connected()) {
      mqttClient.loop();
    }
  }


  // Transmission vers AWS IoT Core
  publishDevice(device, telemetry);
}


// INITIALISATION DU MICROCONTROLEUR
void setup() {

  Serial.begin(115200);

  delay(700);

  Serial.println(
      "ESP32 / SNMP multi-interfaces / Containerlab"
  );

  // Initialisation de l'adresse IP du relais SNMP.
  if (!relayIP.fromString(WSL_IP)) {

    Serial.println(
        "[ERREUR] WSL_IP doit etre une adresse IPv4 valide."
    );

    while (true) {
      delay(1000);
    }
  }

  // Connexion Wi-Fi.
  WiFi.mode(WIFI_STA);

  WiFi.begin(WIFI_SSID, "", 6);

  Serial.print(
      "Connexion WiFi Wokwi"
  );

  uint32_t started = millis();

  while (
      WiFi.status() != WL_CONNECTED &&
      (uint32_t)(millis() - started) < 20000
  ) {

    delay(500);

    Serial.print('.');
  }

  if (WiFi.status() == WL_CONNECTED) {

    Serial.printf(
        "\nWiFi OK IP=%s\n",
        WiFi.localIP().toString().c_str()
    );

  } else {

    Serial.println(
        "\nWiFi indisponible, "
        "nouvelle tentative dans loop()."
    );
  }


  // ==========================================================
  // Synchronisation de l'horloge par NTP
  // ==========================================================

  if (WiFi.status() == WL_CONNECTED) {

    configTime(
        0,
        0,
        "pool.ntp.org",
        "time.google.com"
    );

    uint32_t syncStart = millis();

    while (
        time(nullptr) < 1700000000 &&
        (uint32_t)(millis() - syncStart) < 12000
    ) {

      delay(300);
    }

    Serial.printf(
        "[NTP] Horloge %s\n",
        time(nullptr) >= 1700000000
        ? "OK"
        : "indisponible"
    );
  }

  // Initialisation MQTT/TLS.
  setupMqtt();

  // Initialisation UDP.
  udp.begin(ESP32_UDP_PORT);
}


// ============================================================
// BOUCLE PRINCIPALE ET SYNCHRONISATION DES CYCLES
// ============================================================

void loop() {

  // ==========================================================
  // Verification de la connexion Wi-Fi
  // ==========================================================

  if (WiFi.status() != WL_CONNECTED) {

    static uint32_t lastReconnect = 0;

    if (
        (uint32_t)(millis() - lastReconnect) >= 10000
    ) {

      lastReconnect = millis();

      Serial.println(
          "[WiFi] Reconnexion..."
      );

      WiFi.reconnect();
    }

    delay(200);

    return;
  }


  // Verification de l'heure UTC
  time_t now = time(nullptr);

  if (now < 1700000000) {

    static uint32_t lastSyncAttempt = 0;

    if (
        lastSyncAttempt == 0 ||
        (uint32_t)(
            millis() - lastSyncAttempt
        ) >= 15000
    ) {

      lastSyncAttempt = millis();

      configTime(
          0,
          0,
          "pool.ntp.org",
          "time.google.com"
      );

      Serial.println(
          "[NTP] Attente de la synchronisation UTC."
      );
    }

    delay(100);

    return;
  }


  // Calcul de l'identifiant du cycle actuel
  uint64_t cycleId =
      (uint64_t)now / CYCLE_SECONDS;


  // Au demarrage, attendre le prochain cycle complet.
  if (lastCycleId == 0) {

    lastCycleId = cycleId;
  }


  // Verification du debut d'un nouveau cycle
  if (
      cycleId > lastCycleId &&
      (uint64_t)now % CYCLE_SECONDS <
      CYCLE_START_TOLERANCE_S
  ) {

    // Detecter les cycles manques.
    if (cycleId > lastCycleId + 1) {

      Serial.printf(
          "[AVERTISSEMENT] %llu cycle(s) manque(s)\n",
          (unsigned long long)(
              cycleId - lastCycleId - 1
          )
      );
    }

    // Memoriser l'identifiant du nouveau cycle.
    lastCycleId = cycleId;

    uint32_t started = millis();

    Serial.printf(
        "[CYCLE] cycle_id=%llu\n",
        (unsigned long long)cycleId
    );

    Serial.println(
        "\n======= CYCLE DE COLLECTE SNMP "
        "MULTI-INTERFACES ======="
    );


    // Recuperation de l'inventaire et collecte SNMP
    if (refreshInventory()) {

      // Tous les equipements partagent le meme cycle_id.
      for (Device& device : devices) {

        pollDevice(device, cycleId);
      }

    } else {

      Serial.println(
          "[HTTP] Inventaire indisponible : "
          "collecte ignoree pour ce cycle."
      );
    }


    // Verification de la duree totale du cycle
    uint32_t elapsed = millis() - started;

    if (elapsed > CYCLE_MS) {

      Serial.printf(
          "[AVERTISSEMENT] Cycle de %lu ms "
          "> periode de %lu ms\n",
          (unsigned long)elapsed,
          (unsigned long)CYCLE_MS
      );
    }
  }


  // Maintenir la connexion MQTT.
  if (mqttClient.connected()) {

    mqttClient.loop();
  }

  delay(10);
}