FROM ghcr.io/srl-labs/network-multitool:latest

USER root

RUN apk add --no-cache net-snmp net-snmp-tools

COPY snmpd.conf /etc/snmp/snmpd.conf
