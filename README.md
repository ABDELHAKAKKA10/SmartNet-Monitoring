# SmartNet Monitoring — Supervision Intelligente

## Présentation du projet

Conception et réalisation d'un système IoT intelligent de
supervision réseau et de détection explicable des anomalies
basé sur le Cloud AWS.

Le système permet de collecter, stocker, analyser et visualiser
les métriques des équipements réseau et de leurs interfaces.

## Fonctionnalités principales

- Découverte automatique des équipements réseau et des interfaces.
- Collecte synchronisée des mesures SNMP et ICMP toutes les 30 secondes.
- Transmission sécurisée des données via MQTT.
- Stockage des mesures dans Amazon RDS PostgreSQL.
- Analyse automatique des observations via Amazon SQS et AWS Lambda.
- Détection des anomalies avec Isolation Forest et des règles.
- Explication des anomalies à l'aide de SHAP.
- Visualisation des métriques et des résultats dans ThingsBoard CE.

## Architecture globale

```mermaid
flowchart TD
    A[Infrastructure réseau - Containerlab] --> B[ESP32 - SNMP]
    A --> C[Collecteur Python - ICMP]
    B --> D[AWS IoT Core]
    C --> D
    D --> E[Lambda1 - Ingestion]
    E --> F[(Amazon RDS PostgreSQL)]
    E --> G[Amazon SQS]
    G --> H[Lambda3 - Détection des anomalies]
    I[Amazon S3 - Modèles IA] --> H
    F --> H
    H --> F
    F --> J[Lambda4 - Lecture des données]
    J --> K[Connecteur Python]
    K --> L[ThingsBoard CE]
```

## Technologies utilisées

### Infrastructure réseau et IoT

- Containerlab
- Docker
- ESP32
- Wokwi
- SNMP
- ICMP
- MQTT

### Cloud AWS

- AWS IoT Core
- AWS Lambda
- Amazon RDS PostgreSQL
- Amazon S3
- Amazon SQS
- Amazon ECR
- Amazon VPC
- AWS Secrets Manager
- Amazon CloudWatch
- IAM

### Intelligence artificielle

- Python
- Pandas
- NumPy
- Scikit-learn
- Isolation Forest
- SHAP

### Automatisation et visualisation

- Terraform
- ThingsBoard Community Edition

## Organisation du projet

| Dossier | Description |
|---------|-------------|
| snmp-image/ | Image Docker des équipements réseau |
| esp32_snmp/ | Programme ESP32 de collecte SNMP |
| thingsboard/ | Configuration Docker de ThingsBoard CE |
| cloud/ai/ | Entraînement et explicabilité des modèles |
| cloud/lambda/ | Ingestion des mesures et migrations PostgreSQL |
| cloud/lambda3/ | Détection et explication des anomalies |
| cloud/lambda4/ | Récupération des données pour ThingsBoard |
| cloud/sql/ | Schéma et migrations PostgreSQL |
| cloud/terraform/ | Infrastructure AWS |
| cloud/scripts/ | Provisionnement des certificats IoT |
| cloud/thingsboard/ | Connecteur Python vers ThingsBoard |

## Tableaux de bord

1. Vue générale de l'infrastructure réseau.
2. Supervision des équipements réseau.
3. Supervision des interfaces réseau.
4. Anomalies et explicabilité.

## Prérequis

- Linux ou WSL2
- Docker et Docker Compose
- Containerlab
- Python 3
- AWS CLI
- Terraform
- Arduino IDE et Wokwi
- Compte AWS configuré

## Installation des dépendances locales

```bash
python3 -m venv .venv-iot
source .venv-iot/bin/activate
pip install -r requirements.txt
```

## Démarrage

Après configuration de l'infrastructure AWS, des certificats
IoT, du firmware ESP32 et de ThingsBoard :

```bash
./start_iot_lab.sh
./start_supervision.sh
```

Les scripts actuels utilisent le répertoire ~/iot-lab.
Il convient d'adapter leurs chemins en cas d'installation
dans un autre répertoire.

Les packages Lambda doivent être reconstruits et les modèles
IA ainsi que les fichiers de référence SHAP doivent être
disponibles dans Amazon S3 avant le déploiement.

## Cadre du projet

Projet académique portant sur l'intégration de l'IoT,
du Cloud Computing et de l'intelligence artificielle
dans la supervision des infrastructures réseau.
