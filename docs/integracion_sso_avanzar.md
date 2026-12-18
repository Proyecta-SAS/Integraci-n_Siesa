# SSO con Avanzar Services

Siesa se muestra dentro del portal Avanzar Services (iframe) y acepta el inicio de
sesion del Keycloak de Avanzar. El login con usuario y contrasena se conserva como
respaldo del administrador.

## Rutas

| Ruta | Funcion |
| --- | --- |
| `GET /portal/login` | Inicia el login con Keycloak. Al terminar redirige siempre a `PORTAL_RETURN_URL`. |
| `GET /auth/sso` | Mismo login; al terminar entra a `/resumen`. |
| `GET /auth/callback` | Retorno de Keycloak. Unica URL registrada en el cliente. |
| `GET /api/auth/options` | Indica a la pantalla de login si se muestra "Ingresar con Avanzar Services". |
| `GET /logout` | Cierre de sesion local para el cierre global del portal (Guia de integracion, Paso 5). |

El destino final se fija en el servidor al iniciar el login y nunca se toma de un
parametro de la URL.

## Validaciones

- Authorization Code + PKCE S256, con `state` y `nonce` aleatorios de un solo uso
  (expiran a los 10 minutos). El `state` queda ligado al navegador mediante la
  cookie `siesa_oidc` (HttpOnly, SameSite=Lax, ruta `/auth/callback`).
- Canje del codigo con `client_secret_basic`.
- ID token: firma RS256 contra el JWKS publicado en el discovery (con recarga si
  Keycloak rota llaves), `iss` exacto, `aud` = `OIDC_CLIENT_ID` (con `azp` si hay
  varias audiencias), `exp` vigente (60 s de tolerancia), `nonce` y
  `email_verified` = `true`. Se rechaza cualquier algoritmo distinto de RS256 y
  llaves menores de 2048 bits.
- El discovery debe publicar exactamente el mismo `issuer` configurado.

La verificacion RS256 usa solo la libreria estandar de Python: reconstruye la
codificacion PKCS#1 v1.5 completa esperada y la compara en tiempo constante.

## Usuarios

- La persona se identifica por `iss` + `sub` (tabla `user_identities`). Nunca por
  `preferred_username`.
- En el primer ingreso se asocia a la cuenta Siesa activa cuyo usuario sea el correo
  verificado. Despues se identifica siempre por `sub`, aunque cambie el correo.
- Una cuenta Siesa solo puede quedar ligada a una identidad Keycloak; otra cuenta
  con el mismo correo recibe acceso denegado.
- Si la persona no esta autorizada en Siesa se responde **Acceso denegado** (403).
  No se crean usuarios ni permisos automaticamente.

Administracion (desde la consola del servicio en Railway):

```powershell
python -m siesa_payments.manage authorize-sso --email persona@avanzarsoluciones.com
python -m siesa_payments.manage deactivate-user --email persona@avanzarsoluciones.com
```

`authorize-sso` crea la cuenta sin contrasena local (solo puede entrar por SSO) o
reactiva una existente. `deactivate-user` retira el acceso y cierra sus sesiones.

Desde la version 0.5.0 un administrador tambien crea estas cuentas en el modulo
**Usuarios** del portal (`/usuarios`), con el rol usuario o administrador. Ver
"Usuarios y roles" en el README.

## Iframe

`Content-Security-Policy: frame-ancestors` toma el origen de `PORTAL_RETURN_URL`
(`https://services.avanzarsoluciones.com`). Sin esa variable vuelve a `'none'`.
La cookie de sesion sigue con `SameSite=Lax`: el portal y Siesa estan bajo
`avanzarsoluciones.com` (mismo sitio), por lo que se envia dentro del iframe.

## Cierre de sesion global (Paso 5 de la guia del portal)

Cuando la persona presiona "Cerrar sesion" en el portal, este carga en un iframe
oculto la URL de cierre local de cada aplicacion y despues cierra su propia
sesion y la de Keycloak.

URL de Siesa: `https://siesa.avanzarsoluciones.com/logout` (produccion; en otros
ambientes, la misma ruta `/logout` sobre el dominio del ambiente).

Cumple el estandar del portal:

- `GET` sin confirmacion ni pantallas intermedias; responde 200 con una pagina
  minima.
- Borra unicamente la sesion local (elimina el registro en `app_sessions` y la
  cookie `siesa_session`). No toca la sesion de Keycloak ni redirige a su login.
- Idempotente: sin sesion activa responde igual, sin error.
- Se puede cargar en iframe desde el origen de `PORTAL_RETURN_URL` (misma CSP
  `frame-ancestors` del resto de la aplicacion; no se envia `X-Frame-Options`).
- Solo consulta la base local, muy por debajo de los 2 segundos exigidos.
- Es `GET` sin CSRF a proposito: el portal no tiene un token ligado a la sesion
  de Siesa. El riesgo se limita a que un tercero fuerce un cierre de sesion.

El boton interno "Salir" sigue usando `POST /api/auth/logout` con CSRF.

## Variables en Railway

```text
OIDC_ISSUER=https://keycloak-dev-375092879765.us-central1.run.app/realms/avanzar-dev
OIDC_CLIENT_ID=siesa-integracion
OIDC_CLIENT_SECRET=<entregado por canal seguro>
OIDC_REDIRECT_URI=https://siesa.avanzarsoluciones.com/auth/callback
PORTAL_RETURN_URL=https://services.avanzarsoluciones.com/?abrir=SIESA
```

Ademas, `siesa.avanzarsoluciones.com` debe configurarse como dominio propio del
servicio en Railway (Settings > Networking > Custom Domain) con su registro DNS.

## Prueba conjunta

1. Autorizar los correos de prueba con `authorize-sso`.
2. Abrir `https://siesa.avanzarsoluciones.com/auth/sso` en una pestana: debe pedir
   Keycloak y entrar a `/resumen`.
3. Desde el portal, abrir Siesa: `/portal/login` debe volver a
   `https://services.avanzarsoluciones.com/?abrir=SIESA` y el iframe cargar `/resumen`.
4. Con un correo no autorizado debe aparecer "Acceso denegado".
