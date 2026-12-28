# Reaching the library over HTTPS with Tailscale Serve

A phone's browser that redirects to https cannot open a plain `http://` address. On a tailnet, Tailscale Serve gives the
library a real certificate for its machine name and terminates TLS, so nothing is installed or configured in the library
beyond three lines of `config.toml`.

## How blue is set up

Since 28 Dec blue runs the library from the published image with Docker compose on the host's network (docs/docker.md, "An
existing install that talks to services on its host"). Everything below is unchanged: the container listens on the host's
loopback 8801 and Serve points at it.

1. The library listens on this machine's loopback only, so the only way in is through Serve:

   ```toml
   host = "127.0.0.1"
   port = 8801
   ```

2. Serve answers on the tailnet name and passes requests to it (this is stored by Tailscale and survives a restart):

   ```
   tailscale serve --bg --https=8800 http://127.0.0.1:8801
   ```

   Other Serve ports are untouched; a different service on 443 is not affected.

3. The library is told the address people use, so its cookies are `Secure`, and which proxy to believe:

   ```toml
   base_url = "https://blue.tailefbcd2.ts.net:8800"
   trusted_proxies = ["127.0.0.1"]
   proxy_header = "X-Unused-<something random>"
   ```

   `trusted_proxies` makes the library believe `X-Forwarded-For`, which Serve sets, so the sign-in slowdown counts each
   client by its own tailnet address instead of everybody as 127.0.0.1.

## Why `proxy_header` is a name nothing sends

`proxy_header` is the header a trusted proxy puts a signed-in username in (Authelia, Authentik); the library signs that
member in without a password. Serve is not that kind of proxy: it sets `Tailscale-User-Login` (a Tailscale login such as
`someone@github`) on every request, which is not a household member's name, so pointing `proxy_header` at it makes the
library refuse every page ("The proxy signed in ..., who is not a member of this household"). Leaving it at the default
`Remote-User` is worse: a client could send that header itself and, because `127.0.0.1` is trusted, be signed in as any
member. A header name nobody sends turns proxy sign-in off while keeping `trusted_proxies` for the client address. Check
after any change that a request with a forged `Remote-User` or `Tailscale-User-Login` header is still sent to the sign-in
page.

## Checking it

```
curl -s https://blue.tailefbcd2.ts.net:8800/api/v1/health      # {"status":"ok",...}
curl -s -o /dev/null -w "%{http_code} %{redirect_url}\n" https://blue.tailefbcd2.ts.net:8800/   # 303 to /sign-in
```

The sign-in cookie must come with `Secure; HttpOnly; SameSite=Lax`.
