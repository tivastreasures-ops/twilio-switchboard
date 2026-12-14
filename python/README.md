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
