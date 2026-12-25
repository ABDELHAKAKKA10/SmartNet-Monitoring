FROM public.ecr.aws/lambda/python:3.13

# VARIABLES D'ENVIRONNEMENT
ENV NUMBA_CACHE_DIR=/tmp/numba \
    OPENBLAS_NUM_THREADS=1 \
    OMP_NUM_THREADS=1 \
    MKL_NUM_THREADS=1


# INSTALLATION DES DEPENDANCES
COPY requirements.txt ${LAMBDA_TASK_ROOT}/

RUN python -m pip install \
    --no-cache-dir \
    --only-binary=:all: \
    -r ${LAMBDA_TASK_ROOT}/requirements.txt \
    && python -m pip check


# COPIE DES FICHIERS PYTHON ET CERTIFICAT RDS
COPY lambda_handler.py \
     rule_based_detector.py \
     features.py \
     shap_explainer.py \
     db_common.py \
     global-bundle.pem \
     ${LAMBDA_TASK_ROOT}/


# COPIE DES MIGRATIONS SQL
COPY --from=migrations \
     002_anomalies.sql \
     004_analysis_cycles.sql \
     ${LAMBDA_TASK_ROOT}/

# POINT D'ENTREE DE LAMBDA3
CMD ["lambda_handler.lambda_handler"]