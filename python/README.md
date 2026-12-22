# Olympus Switchboard, Python version

The same phone line as the Node version in `../src`, written for Python hosts
(for example PythonAnywhere's ASGI websites). Same settings (environment
variables, see `../.env.example`), same content pack (`../content/olympus`),
same TwiML, prompts and website API. The Node version is unchanged and is
still the main build.

It passes the same 40 simulated call tests as the Node version
(`python/tests` mirrors `test/`, test by test).

## Run the tests

    cd python
    python3 -m pip install -r requirements-dev.txt
    python3 -m pytest -q

## Run the server

    cd python
    python3 -m pip install -r requirements.txt
    python3 -m olympus                                   # listens on $PORT (8080)
    # or, where the host starts ASGI apps itself:
    uvicorn olympus.asgi:app --host 0.0.0.0 --port 8080

Run one process with one worker: live calls, the spending cap's held minutes
and the call tokens are kept in memory. `NODE_ENV=production` or
`APP_ENV=production` turns on the same startup checks as the Node version.

Twilio needs a public https address with WebSocket support for `/relay`, and
`DATA_DIR` must survive restarts (caller memory and the month's spend are
kept there).

## Settings from a file

PythonAnywhere's ASGI websites have no page for environment variables, so the
app also reads a `.env` file before it starts: `ENV_FILE` if set, otherwise
`python/.env`, otherwise the repo's `.env`. Real environment variables win
over the file. `.env` is in `.gitignore`; never commit it.

## PythonAnywhere (ASGI website, beta)

ASGI websites on PythonAnywhere are a beta feature, made from the command line.
Their help page does not mention WebSockets; PythonAnywhere staff confirmed on
their forum (Feb 27 2025) that WebSockets work on them. There are no static
file mappings (this app needs none). Logs are in
`/var/log/olympus.toomanytabsopen.net.error.log` and `.server.log`.

In a PythonAnywhere Bash console (account AkariLaw26):

    git clone -b claude/project-thread-rmml84 https://github.com/tivastreasures-ops/twilio-switchboard.git ~/olympus-switchboard
    ~/.virtualenvs/olympus_test/bin/pip install -r ~/olympus-switchboard/python/requirements.txt
    mkdir -p ~/olympus-data
    python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # use as MEMORY_SECRET
    nano ~/olympus-switchboard/python/.env && chmod 600 ~/olympus-switchboard/python/.env

`.env` needs at least:

    APP_ENV=production
    PUBLIC_BASE_URL=https://olympus.toomanytabsopen.net
    TWILIO_AUTH_TOKEN=...      # the (sub)account that owns the number
    ANTHROPIC_API_KEY=...
    MEMORY_SECRET=...
    DATA_DIR=/home/AkariLaw26/olympus-data

Optional: `UNLIMITED_NUMBERS` (your own phone, E.164), `ADMIN_KEY`, the rest of
`../.env.example`.

Swap the test site for the real app (one uvicorn worker, the default):

    pa website delete --domain olympus.toomanytabsopen.net
    pa website create --domain olympus.toomanytabsopen.net --command '/home/AkariLaw26/.virtualenvs/olympus_test/bin/uvicorn --app-dir /home/AkariLaw26/olympus-switchboard/python --uds ${DOMAIN_SOCKET} olympus.asgi:app'
    pa website get --domain olympus.toomanytabsopen.net        # shows the CNAME target

Then, in this order: add the CNAME `olympus` at the DNS host, run
`pa website create-autorenew-cert --domain olympus.toomanytabsopen.net`, and set
the Twilio number's "A call comes in" webhook to
`POST https://olympus.toomanytabsopen.net/voice`. After a code or `.env`
change: `pa website reload --domain olympus.toomanytabsopen.net`.
