"""Prueba controlada del checkpoint indicado; independiente de producción y sin entrenamiento."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib,json,os,statistics,time,sys
import torch
from ultralytics import YOLO
ROOT=Path(__file__).resolve().parents[3]
MODEL=ROOT/'code'/'bestv2'/'best.pt'
IMAGE=ROOT/'code'/'predicciones'/'prueba'/'LC C4.jpg'
OUT=Path(__file__).resolve().parent/'bestv2_concurrencia_cpu_20261110.json'
os.environ['OMP_NUM_THREADS']='1';os.environ['OPENBLAS_NUM_THREADS']='1'
torch.set_num_threads(1)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def run(i):
    start=time.perf_counter()
    try:
        yolo=YOLO(str(MODEL))
        result=yolo.predict(source=str(IMAGE),conf=0.25,imgsz=640,device='cpu',verbose=False)[0]
        boxes=len(result.boxes) if result.boxes is not None else 0
        masks=len(result.masks.data) if result.masks is not None else 0
        return {'index':i,'status':'OK','latencia_s':round(time.perf_counter()-start,3),'boxes':boxes,'masks':masks,'task':yolo.task,'names':{str(k):str(v) for k,v in result.names.items()}}
    except Exception as e:return {'index':i,'status':'ERROR','latencia_s':round(time.perf_counter()-start,3),'error_class':type(e).__name__,'error':str(e)[:250]}
if __name__=='__main__':
    result={'entorno':'Windows local CPU, inference CPU sin Docker ni VPS','fecha':'2026-11-10','model_path':'code/bestv2/best.pt','sha256_modelo':sha(MODEL),'modelo_bytes':MODEL.stat().st_size,'imagen_path':'code/predicciones/prueba/LC C4.jpg','sha256_imagen':sha(IMAGE),'tipo':'3 inferencias lanzadas al mismo tiempo con 3 instancias separadas de YOLO','concurrencia':3,'umbrales':'No predefinidos para rendimiento científico'}
    start=time.perf_counter()
    with ThreadPoolExecutor(max_workers=3) as pool: result['ejecuciones']=sorted(list(pool.map(run,range(1,4))),key=lambda x:x['index'])
    result['total_s']=round(time.perf_counter()-start,3)
    result['errores']=sum(1 for x in result['ejecuciones'] if x['status']!='OK')
    if not result['errores']:
        result['latencia_media_s']=round(statistics.mean(x['latencia_s'] for x in result['ejecuciones']),3)
        result['latencia_max_s']=round(max(x['latencia_s'] for x in result['ejecuciones']),3)
        result['conteos_coinciden']=len({x['boxes'] for x in result['ejecuciones']})==1
    OUT.write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2))
    sys.exit(1 if result['errores'] else 0)
