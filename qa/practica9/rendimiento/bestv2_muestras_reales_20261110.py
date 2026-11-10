from pathlib import Path
import json,hashlib,time
from ultralytics import YOLO
import torch
ROOT=Path(__file__).resolve().parents[3]
folder=Path(r'C:\Users\josse\Downloads\CA-AG-P8.1-20261104T134046Z-1-001\PNG')
model_path=ROOT/'code'/'bestv2'/'best.pt'
paths=[folder/'LC C4.png',folder/'LD C12.png',folder/'LB C6.png']
torch.set_num_threads(1)
model=YOLO(str(model_path))
rows=[]
for path in paths:
    tic=time.perf_counter()
    try:
        r=model.predict(source=str(path),conf=0.25,imgsz=640,device='cpu',verbose=False)[0]
        counts={str(v):sum(1 for class_idx in r.boxes.cls.int().tolist() if class_idx==k) for k,v in r.names.items()}
        rows.append({'image':path.name,'bytes':path.stat().st_size,'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'status':'OK','boxes':len(r.boxes),'masks':len(r.masks) if r.masks else 0,'class_counts':counts,'time_s':round(time.perf_counter()-tic,3)})
    except Exception as e:rows.append({'image':path.name,'status':'ERROR','error_type':type(e).__name__,'message':str(e)[:200]})
out={'model':'code/bestv2/best.pt','sha256_model':hashlib.sha256(model_path.read_bytes()).hexdigest(),'task':model.task,'names':{str(k):str(v) for k,v in model.names.items()},'threshold':0.25,'input_size':640,'device':'cpu','training_or_ground_truth_used':False,'results':rows}
file=ROOT/'qa'/'practica9'/'rendimiento'/'bestv2_muestras_reales_20261110.json';file.write_text(json.dumps(out,indent=2,ensure_ascii=False),encoding='utf-8');print(json.dumps(out,ensure_ascii=False,indent=2))
