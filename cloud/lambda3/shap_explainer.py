"""NetSentinel AI: explain the score of existing Isolation Forest models."""
import argparse
import json
from pathlib import Path
import joblib
import numpy as np
import pandas as pd
import shap
import sklearn

class AnomalyExplainer:
    def __init__(self, model_path, background):
        # Only load trusted Joblib artifacts.
        artifact = joblib.load(model_path)
        self.model = artifact['model']
        self.features = list(artifact['features'])
        self.kind = artifact['kind']
        if artifact['versions']['scikit_learn'] != sklearn.__version__:
            raise RuntimeError('Scikit-learn version differs from training')
        if list(self.model.feature_names_in_) != self.features:
            raise ValueError('Unexpected model feature order')
        self.background = self._frame(background)
        if self.background.empty:
            raise ValueError('Empty background')
        masker = shap.maskers.Independent(self.background, max_samples=len(self.background))
        self.explainer = shap.Explainer(self.anomaly_score, masker, algorithm='exact', feature_names=self.features)

    def _frame(self, X):
        if isinstance(X, pd.DataFrame):
            frame = X.loc[:, self.features].astype(float)
        else:
            frame = pd.DataFrame(X, columns=self.features, dtype=float)
        if not np.isfinite(frame.to_numpy()).all() or (frame < 0).any().any():
            raise ValueError('Invalid or missing features')
        for name in self.features:
            if name.endswith('_pct') and (frame[name] > 100.0001).any():
                raise ValueError(f'Invalid percentage: {name}')
        return frame

    def anomaly_score(self, X):
        return -self.model.score_samples(self._frame(X))

    def explain(self, observation):
        X = self._frame(pd.DataFrame([observation]))
        prediction = int(self.model.predict(X)[0])
        score = float(self.anomaly_score(X)[0])
        result = dict(model=self.kind, score_definition='-score_samples', prediction=prediction,
                      anomaly_score=score, threshold=float(-self.model.offset_),
                      features={k: float(X.iloc[0][k]) for k in self.features})
        if prediction == 1:
            result['feature_contributions'] = None
            return result
        explanation = self.explainer(X)
        base = float(np.asarray(explanation.base_values).reshape(-1)[0])
        values = np.asarray(explanation.values, dtype=float)[0]
        reconstructed = base + float(values.sum())
        if not np.isclose(score, reconstructed, atol=1e-8, rtol=0):
            raise RuntimeError('SHAP additivity check failed')
        contributions = {k: float(v) for k, v in zip(self.features, values)}
        positive = sorted((k for k in contributions if contributions[k] > 0), key=contributions.get, reverse=True)
        result.update(base_value=base, feature_contributions=contributions,
                      main_metric=positive[0] if positive else None,
                      reconstructed_score=reconstructed, additivity_error=abs(score-reconstructed))
        return result


def main():
    from train_models import prepare, read_data
    p = argparse.ArgumentParser()
    p.add_argument('--data', type=Path, default=Path('data'))
    p.add_argument('--models', type=Path, default=Path('models'))
    p.add_argument('--reports', type=Path, default=Path('reports'))
    p.add_argument('--background', type=Path, default=Path('background'))
    args = p.parse_args()
    args.reports.mkdir(parents=True, exist_ok=True)
    args.background.mkdir(parents=True, exist_ok=True)
    for kind in ('equipements', 'interfaces'):
        train = read_data(args.data / f'{kind}_train.csv', kind)
        normal = train.loc[train.is_anomaly == 0]
        reference = prepare(normal, kind).sample(n=min(64, len(normal)), random_state=42)
        ref_path = args.background / f'{kind}_background.csv'
        reference.to_csv(ref_path, index=False)
        engine = AnomalyExplainer(args.models / f'isolation_forest_{kind}.joblib', pd.read_csv(ref_path))
        test = read_data(args.data / f'{kind}_test.csv', kind)
        X = prepare(test, kind)
        examples, found = [], set()
        for start in range(0, len(X), 2048):
            block = X.iloc[start:start + 2048]
            predictions = engine.model.predict(block)
            for label in (1, -1):
                indices = np.flatnonzero(predictions == label)
                if label in found or not len(indices):
                    continue
                i = start + int(indices[0])
                result = engine.explain(X.iloc[i].to_dict())
                result['device_id'] = str(test.iloc[i].device_id)
                result['timestamp'] = test.iloc[i].timestamp.isoformat()
                if kind == 'interfaces':
                    result['if_name'] = str(test.iloc[i].if_name)
                examples.append(result)
                found.add(label)
            if len(found) == 2:
                break
        report = dict(background_rows=len(reference), shap_version=shap.__version__, examples=examples)
        (args.reports / f'{kind}_shap.json').write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
        print(json.dumps(report, indent=2, allow_nan=False), flush=True)
        if found != {1, -1}:
            print(f'Warning: not both prediction classes found for {kind}', flush=True)

if __name__ == '__main__':
    main()
