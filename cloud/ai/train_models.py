import argparse, json, sys
from pathlib import Path
import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.metrics import confusion_matrix, precision_score, recall_score, f1_score, average_precision_score, roc_auc_score

FEATURES = {'equipements': ['cpu_pct','ram_pct','latency_avg_ms','packet_loss_pct','rtt_variation_ms'], 'interfaces': ['utilization_in_pct','utilization_out_pct']}

def prepare(df, kind):
    if kind == 'interfaces':
        a = df['throughput_in_mbps'].to_numpy(float)
        b = df['throughput_out_mbps'].to_numpy(float)
        u = df['utilization_pct'].to_numpy(float)
        if not np.isfinite(np.column_stack([a,b,u])).all() or (np.minimum(a,b)<0).any() or ((u<0)|(u>100.0001)).any():
            raise ValueError('Invalid interface metrics')
        m = np.maximum(a,b)
        if ((m==0)&(u!=0)).any(): raise ValueError('Inconsistent utilization')
        df = df.assign(utilization_in_pct=np.divide(a*u,m,out=np.zeros_like(a),where=m>0), utilization_out_pct=np.divide(b*u,m,out=np.zeros_like(b),where=m>0))
    x = df[FEATURES[kind]].astype(float)
    if not np.isfinite(x.to_numpy()).all() or (x<0).any().any(): raise ValueError('Invalid or missing features')
    for name in x.columns:
        if name.endswith('_pct') and (x[name]>100.0001).any(): raise ValueError('Percent outside range')
    return x

def read_data(path,kind):
    df=pd.read_csv(path)
    df['timestamp']=pd.to_datetime(df['timestamp'],utc=True,errors='raise')
    keys=['timestamp','device_id']+(['if_name'] if kind=='interfaces' else [])
    if df[keys].isna().any().any() or df.duplicated(keys).any(): raise ValueError('Missing or duplicate identity/timestamp')
    if not df.is_anomaly.isin([0,1]).all(): raise ValueError('Invalid labels')
    return df.sort_values(keys).reset_index(drop=True)

def metrics(y,pred,scores):
    tn,fp,fn,tp=confusion_matrix(y,pred,labels=[0,1]).ravel()
    return dict(tn=int(tn),fp=int(fp),fn=int(fn),tp=int(tp),precision=float(precision_score(y,pred,zero_division=0)),recall=float(recall_score(y,pred,zero_division=0)),f1=float(f1_score(y,pred,zero_division=0)),false_positive_rate=float(fp/(fp+tn)),roc_auc=float(roc_auc_score(y,scores)),average_precision=float(average_precision_score(y,scores)))

def train(kind,data,out,contamination):
    tr=read_data(data/f'{kind}_train.csv',kind)
    te=read_data(data/f'{kind}_test.csv',kind)
    if tr.timestamp.max()>=te.timestamp.min() or tr.is_anomaly.any(): raise ValueError('Invalid temporal split or training labels')
    xtr,xte=prepare(tr,kind),prepare(te,kind)
    model=IsolationForest(n_estimators=100,max_samples=256,contamination=contamination,max_features=1.0,random_state=42,n_jobs=2)
    print(f'Training {kind}: {len(xtr):,} rows; testing: {len(xte):,}',flush=True)
    model.fit(xtr)
    score=model.score_samples(xte)
    pred=(score-model.offset_<0).astype(int)
    y=te.is_anomaly.to_numpy(int)
    report=dict(model=kind,train_rows=len(tr),test_rows=len(te),features=FEATURES[kind],offset=float(model.offset_),parameters=model.get_params(),test_metrics=metrics(y,pred,-score),recall_by_type={str(t):float(pred[ix].mean()) for t,ix in te[te.is_anomaly==1].groupby('anomaly_type').groups.items()})
    if kind=='equipements':
        hist=pd.concat([tr[['device_id','timestamp','uptime_s']],te[['device_id','timestamp','uptime_s']]],ignore_index=True).sort_values(['device_id','timestamp'])
        reset=(hist.groupby('device_id').uptime_s.diff()<0).reindex(range(len(tr),len(tr)+len(te))).fillna(False).to_numpy()
        report['restart_flags']=int(reset.sum())
        report['restart_rule_recall_on_reset_labels']=float(reset[te.anomaly_type=='uptime_reset'].mean())
    versions=dict(python=sys.version.split()[0],scikit_learn=sklearn.__version__,numpy=np.__version__,pandas=pd.__version__,joblib=joblib.__version__)
    artifact=dict(model=model,features=FEATURES[kind],kind=kind,versions=versions,preprocessing_version='v1',threshold=float(model.offset_))
    path=out/'models'/f'isolation_forest_{kind}.joblib'
    joblib.dump(artifact,path,compress=3)
    loaded=joblib.load(path)
    assert np.allclose(loaded['model'].score_samples(xte.iloc[:10]),score[:10])
    report['versions']=versions
    (out/'reports'/f'{kind}_metrics.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--data',type=Path,default=Path('data'))
    p.add_argument('--output',type=Path,default=Path('.'))
    p.add_argument('--contamination',type=float,default=.01)
    args=p.parse_args()
    if not 0<args.contamination<=.5: p.error('contamination must be in (0,0.5]')
    for name in ['models','reports']: (args.output/name).mkdir(parents=True,exist_ok=True)
    for kind in FEATURES: train(kind,args.data,args.output,args.contamination)
