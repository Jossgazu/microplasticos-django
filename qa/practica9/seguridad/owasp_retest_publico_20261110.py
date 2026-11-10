"""Pruebas HTTP públicas no destructivas. Guarda sólo metadatos, jamás cookies/tokens."""
from pathlib import Path
from datetime import datetime,timezone
import json,requests,ssl,socket
BASES={'frontend':'https://microplasticosveee.netlify.app','backend':'https://microplasticos.duckdns.org'}
checks=[]
def record(name,method,url,headers=None):
    try:
        r=requests.request(method,url,headers=headers,timeout=16,allow_redirects=False,stream=True)
        x={'id':name,'method':method,'path':url.replace(BASES['frontend'],'{FRONTEND}').replace(BASES['backend'],'{BACKEND}'),'http':r.status_code,'headers':{k:r.headers.get(k) for k in ('Content-Type','Content-Security-Policy','Content-Security-Policy-Report-Only','X-Frame-Options','Strict-Transport-Security','Access-Control-Allow-Origin','X-Content-Type-Options') if r.headers.get(k) is not None},'cookies':[{'name':c.name,'secure':c.secure,'httponly':('HttpOnly' in c._rest),'samesite':c._rest.get('SameSite')} for c in r.cookies]};r.close();checks.append(x)
    except Exception as exc:checks.append({'id':name,'method':method,'error_type':type(exc).__name__})
record('SEC-HTTPS-FRONT','GET',BASES['frontend']+'/')
record('SEC-HTTPS-HEALTH','GET',BASES['backend']+'/healthz/')
record('SEC-COOKIES-CSI','GET',BASES['frontend']+'/api/v1/auth/csrf/')
record('SEC-COOKIES-BACK','GET',BASES['backend']+'/api/v1/auth/csrf/')
record('SEC-ANON-ANALISIS','GET',BASES['backend']+'/api/v1/analisis/111/')
record('SEC-ANON-EXPORT','GET',BASES['backend']+'/api/v1/resultados/exportar/')
record('SEC-ANON-PRIVATE','HEAD',BASES['backend']+'/api/v1/private-media/analisis/111/original/')
record('SEC-LEGACY-MEDIA','HEAD',BASES['backend']+'/media/analisis/originales/LL_C13.png')
record('SEC-CORS-OK','OPTIONS',BASES['backend']+'/api/v1/muestras/',{'Origin':BASES['frontend'],'Access-Control-Request-Method':'GET'})
record('SEC-CORS-BAD','OPTIONS',BASES['backend']+'/api/v1/muestras/',{'Origin':'https://evil.example','Access-Control-Request-Method':'GET'})
out={'fecha_utc':datetime.now(timezone.utc).isoformat(),'metodo':'GET/HEAD/OPTIONS, sin autenticación, sin carga activa ni fuerza bruta','herramienta':'requests + HTTPS verification','checks':checks,'interpretacion':'Un código HTTP 200 sobre /media físico sin JWT es una exposición en URL conocida. El resto del OWASP Top 10 requiere pruebas adicionales.'}
p=Path(__file__).with_name('owasp_retest_publico_20261110.json');p.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8')
for c in checks:print(c['id'],c.get('http','ERROR'),c.get('headers',{}).get('Access-Control-Allow-Origin',''))
