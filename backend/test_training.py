import unittest
import shutil
import uuid
from pathlib import Path
import numpy as np
from sklearn.tree import DecisionTreeClassifier
from train_railguard import split_groups, cpp_header, ood_predict, native_parity, baseline_comparison
from railguard_features import ML_TIME,NAMES


class TrainingTest(unittest.TestCase):
    def test_group_isolation(self):
        y = np.tile(["NORMAL","LOOSE","SEVERELY_LOOSE","DISCONNECTED"], 10)
        groups = np.repeat([f"setup-{i}" for i in range(10)],4)
        train,val,test=split_groups(y,groups)
        self.assertEqual(len(train)+len(val)+len(test),len(y))
        self.assertFalse(set(groups[train])&set(groups[val]))
        self.assertFalse(set(groups[train])&set(groups[test]))
        self.assertFalse(set(groups[val])&set(groups[test]))

    def test_export_and_out_of_distribution(self):
        # Artificial vectors only exercise the exporter and never become a model artifact.
        x=np.array([[1]*7,[1.1]*7,[2]*7,[2.1]*7],dtype=np.float32)
        y=np.array(["NORMAL","NORMAL","LOOSE","LOOSE"])
        model=DecisionTreeClassifier(max_depth=2,random_state=42).fit(x,y)
        low=x.min(axis=0)-.1;high=x.max(axis=0)+.1
        header=cpp_header(model,ML_TIME,low,high,"unit-test")
        self.assertIn("predictModel",header)
        self.assertEqual(ood_predict(model,np.array([[10]*7]),low,high)[0],"UNKNOWN")

    @unittest.skipUnless(shutil.which("g++"),"native C++ compiler required")
    def test_generated_model_native_parity(self):
        x=np.array([[1]*7,[1.1]*7,[2]*7,[2.1]*7],dtype=np.float32)
        y=["NORMAL","NORMAL","LOOSE","LOOSE"]
        model=DecisionTreeClassifier(max_depth=2,random_state=42).fit(x,y)
        low=x.min(axis=0)-.1;high=x.max(axis=0)+.1
        folder=Path(__file__).with_name("data")/f"model-unit-{uuid.uuid4().hex}"
        folder.mkdir(parents=True)
        try:
            (folder/"model.h").write_text(cpp_header(model,ML_TIME,low,high,"unit-test"))
            rows=[dict(zip(ML_TIME,r)) for r in [*x,[10]*7]]
            native_parity(folder,rows,[*y,"UNKNOWN"],ML_TIME)
        finally:
            for name in ("model.h","model_vectors.csv","model_parity.cpp","model_parity.exe"):
                (folder/name).unlink(missing_ok=True)
            folder.rmdir()
