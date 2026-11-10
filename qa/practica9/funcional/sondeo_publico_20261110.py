import requests,json,datetime
urls=['https://microplasticosveee.netlify.app/','https://microplasticosveee.netlify.app/registro','https://microplasticosveee.netlify.app/api/v1/auth/csrf/','https://microplasticos.duckdns.org/api/v1/auth/csrf/','https://microplasticos.duckdns.org/healthz/','https://microplasticos.duckdns.org/media/analisis/originales/LL_C13.png']
for url in urls:
 try:
  r=requests.get(url,timeout=14,allow_redirects=False,headers={'User-Agent':'PFC-Regression-QA/1.0'},stream=True)
  print(json.dumps({'url':url,'status':r.status_code,'content_type':r.headers.get('content-type'),'location':r.headers.get('location'),'hsts':r.headers.get('strict-transport-security'),'csp':bool(r.headers.get('content-security-policy')),'csp_ro':bool(r.headers.get('content-security-policy-report-only')),'frame':r.headers.get('x-frame-options'),'cors':r.headers.get('access-control-allow-origin'),'csrf_cookie_present':'csrftoken' in r.cookies,'cookies':[{ 'name':c.name,'secure':c.secure,'httponly':'HttpOnly' in c._rest, 'samesite':c._rest.get('SameSite')} for c in r.cookies]},ensure_ascii=False))
  r.close()
 except Exception as ex:print(json.dumps({'url':url,'error':type(ex).__name__}))
