# Handling problematic servers

Servers might block you if you send too many requests in a certain amount of time, then you should reduce the number of workers to slow salted down.

However, some servers block bots in general fearing automated access might be with malicious intent. This often includes link checkers although having working links pointing to their pages helps their SEO. Salted also mainly uses HEAD requests which do not load the full webpage, but only the headers. (Full requests are used as backup, but even then only a part is read.)

**Servers that do not support HEAD requests**

Some servers answer a HEAD request with an error although the page works. If the answer is 400, 404, 405, 410 or 501, salted therefore requests the link again with GET, after waiting for `domain_delay`, and only that second answer counts. The report states how often this was necessary.

**Using Browser User Agents**

Some websites block user agents that do not match a browser. Salted provides easy-to-use presets:

```bash
# Use Chrome user agent (recommended)
salted -i ./homepage/ --user_agent chrome

# Use Firefox user agent
salted -i ./homepage/ --user_agent firefox

# Other presets: edge, safari, chrome-mac, chrome-linux
```

When using salted as a library:
```python
import salted

linkcheck = salted.Salted()

# Use a preset
linkcheck.user_agent = salted.get_user_agent('chrome')

linkcheck.check('./homepage/')
```

**Blocked is not dead**

Only the status codes 404 (Not Found) and 410 (Gone) count as a dead link, and only if a GET request gets them, too. A link to a host that does not exist fails a run as well (see below). A 403 (Forbidden) often means that the server blocks bots while the page works in a browser. salted lists such links under EXCEPTIONS, like timeouts and rate limits (429), and they do not fail a run with `--raise_for_dead_links`. Check them by hand or try a browser user agent.

**No connection**

If salted cannot connect to a server, it lists the link under EXCEPTIONS with one of these reasons. Only `Host not found` fails a run with `--raise_for_dead_links`.

| Reason | Meaning |
|---|---|
| `Host not found` | The host name does not exist: the domain is gone, or there is a typo in the link. If the host only exists in your own network, exclude it with `--ignore_domains` where it cannot be reached. |
| `Placeholder host (reserved name)` | The host ends in `.example`, `.invalid`, `.localhost` or `.test`. These names are reserved for examples and never exist. |
| `DNS lookup failed` | The DNS server gave no usable answer. The host may exist. |
| `Certificate rejected` | The certificate could not be verified; the detail in brackets says why, for example `certificate has expired`. If it says `unable to get local issuer certificate` and the page works in a browser, your system may lack a certificate that the browser has. This happens on Windows, which fetches missing ones only on demand. |
| `TLS connection failed` | The server and salted found no common way to encrypt the connection. |
| `Connection refused` | The host exists, but nothing answers on that port. |
| `Connection failed` | Any other reason. |

**Requests to internal addresses**

Salted checks the links it finds, and those come from the documents you point it at. Before each request — and again for every redirect it follows — it refuses targets that address the machine itself or a local network: loopback (`127.0.0.1`, `localhost`, `::1`), the private ranges (`10.x`, `172.16.x`, `192.168.x`), link-local addresses including the cloud metadata endpoint `169.254.169.254`, and the carrier-grade NAT range. Decimal and hexadecimal spellings of those addresses are recognized as well. Blocked targets are listed in the report as an exception.

This check reads the address written in the link; it does **not** look up host names. A name that points at an internal address — whether by intent or by accident — is therefore requested normally. Salted only records the status code, never the response body, so what such a link can reveal is limited to whether something answered. Still, if you check documents you do not control, run salted from a machine that has no access to internal services.