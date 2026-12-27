<p align="center"><img src="assets/logo.svg" width="88" alt="Portlatch logo"></p>
<h1 align="center">Portlatch</h1>
<p align="center"><b>Turns Python functions into an MCP server</b></p>
<p align="center">
  <a href="https://github.com/PRATKIG/portlatch/actions/workflows/tests.yml"><img src="https://github.com/PRATKIG/portlatch/actions/workflows/tests.yml/badge.svg" alt="Tests"></a>
</p>

**Portlatch is a free, open-source toolkit for the Model Context Protocol (MCP).** It turns Python functions into an MCP server that AI apps can use, and it inspects any other MCP server from the command line. It speaks the stateless 2026-07-28 version of the protocol and older ones.

## Quick answers

| Question | Answer |
|---|---|
| **What is Portlatch?** | A free command-line tool and library that turns Python functions into an MCP server |
| **Who is it for?** | Developers who want to connect their own tools to AI assistants, or check a server before they use it |
| **What do I give it?** | Python functions, or the command that starts an MCP server |
| **What do I get?** | A working MCP server, or a report on its tools with suggestions |
| **What does it need?** | Python 3.10 or newer, nothing else |
| **Does it cost anything?** | No. It is open source under the MIT license |

**Jump to:** [Why it exists](#why-it-exists) · [Install](#install) · [Examples](#examples) · [How it works](#how-it-works) · [Limits](#limits) · [FAQ](#faq)

## Why it exists

MCP is a common plug between AI apps and tools. The 2026-07-28 version changed how it works: there is no opening handshake any more, and every request carries what the server needs to know. Apps that speak the older form are still around, so a server has to handle both.

Portlatch does this in a few hundred lines without dependencies. It also answers a practical question: how much of the prompt do these tools use up, and are they described well enough for a model to pick the right one?

## Install

```bash
pip install git+https://github.com/PRATKIG/portlatch
```

It needs Python 3.10 or newer and has no dependencies.

## Examples

The files used here are in the [`examples`](examples) folder.

### Write a server

This is a complete MCP server. Type hints become the schema and the docstring becomes the description.

```python
from portlatch import Server

server = Server("timetable", "1.0.0")


@server.tool(read_only=True)
def find_trains(origin: str, destination: str) -> list:
    """List direct trains between two cities.

    origin: city to leave from
    destination: city to arrive in
    """
    return ["07:04", "09:34"]


server.run()
```

### Inspect any server

See its tools, what they cost in tokens and what could be described better.

```console
$ portlatch inspect -- python3 examples/timetable.py
timetable 1.0.0, protocol 2026-07-28 (stateless)

  book_seat(departure, [travel_class])
      Reserve one seat on a train.
  find_trains(origin, destination, [after])
      List direct trains between two cities.

2 tools, about 210 tokens in every prompt

Could be better
  - book_seat: say what 'departure' means
  - book_seat: say what 'travel_class' means
```

### Call a tool by hand

Useful for debugging. Errors come back the way a model would see them.

```console
$ portlatch call find_trains '{"origin": "Lyon", "destination": "Paris", "after": "09:00"}' -- python3 examples/timetable.py
{"departures": ["09:34", "17:04"]}
```

```console
$ portlatch call find_trains '{"origin": "Lyon", "destination": "Rome"}' -- python3 examples/timetable.py
No direct trains from Lyon to Rome. Known cities: Lyon, Paris.
```

## How it works

- The server reads JSON-RPC messages from standard input and answers on standard output, one per line.
- New clients send their version with every request. Old clients open with `initialize`. Portlatch notices which one it is talking to.
- `print` inside a tool goes to the error stream, so it cannot break the protocol.
- Arguments are checked before your function runs, and mistakes are returned as text the model can fix.
- The inspector starts a server, asks for its tools and looks for missing descriptions.

## Limits

- It supports tools over standard input and output. Resources, prompts and HTTP are not included.
- The token count in `inspect` is an estimate at four characters per token.
- Inspecting a server starts it. Only inspect programs you are willing to run.

## FAQ

### What is an MCP server?

A small program that offers tools to AI apps in a standard way, so the same tool works in every app that speaks the Model Context Protocol.

### What changed in the 2026-07-28 version?

The protocol became stateless. The opening handshake is gone, and each request carries the protocol version and the client's abilities.

### Does it still work with older apps?

Yes. It answers the older `initialize` handshake too.

### How do I add my server to an AI app?

Put the start command into the app's MCP settings, for example `python timetable.py`.

### Why do tool descriptions matter?

The model chooses a tool by its name and description. A parameter without an explanation gets guessed.

### Is it safe to inspect an unknown server?

Inspecting starts the program with your rights. Read the code first or use a sandbox.

## Related work

The [official Python SDK](https://github.com/modelcontextprotocol/python-sdk) (MIT) covers the full protocol. A Portlatch server was tested against its client.

## More free tools

- [Loopwright](https://github.com/PRATKIG/loopwright) runs an AI agent loop that knows when to stop
- [Signoffly](https://github.com/PRATKIG/signoffly) makes AI agents ask a person before risky actions
- [Promptmoat](https://github.com/PRATKIG/promptmoat) defends AI agents against prompt injection

Found a bug or missing something? [Open an issue](https://github.com/PRATKIG/portlatch/issues).

## About the author

Hi, I'm Prateek. I founded [SettleBuddy](https://settlebuddy.io), one AI app for your whole move to a new country. It covers visas, housing, learning the language and settling in.

Made by **Prateek Singh** ([Instagram](https://www.instagram.com/yours_trulyprateek/)), founder of **SettleBuddy** ([settlebuddy.io](https://settlebuddy.io))
