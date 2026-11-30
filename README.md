# Sunrise Hostel Concierge

A Python 3.11+ multi-agent concierge with a four-tool MCP server, trusted guest context, human approval for writes, and bounded model/tool execution.

## Deliverables & Project Assets

* **Source Code Repository :** [sunrise-hostel-concierge](https://github.com/sidhant97/sunrise-hostel-concierge)
* **Working Application:** Fully functional Python 3.11+ interactive CLI (main.py) and automated reference prompt runner (run_reference_prompts.py) backed by a four-tool MCP stdio server, mock JSON datasets (guests.json, menu.json, kitchen_hours.json), and an offline pytest verification suite..
* **Backup Source Code:** [Google Drive Link]
* **Demonstration Video :** [[Google Drive Link](https://drive.google.com/file/d/1jHmtqs_E-lihD_4rogowIxPYdhuF5bmg/view?usp=sharing)] *(walkthrough showcasing prompt R3 with human-in-the-loop order approval, prompt R5 invoking both Booking and Kitchen specialists, and TurnBudget loop-stopping enforcement).*



## Architecture

```text
Guest CLI
   |
   v
Orchestrator (user-facing, session memory, no business tools)
   | delegates complete standalone instructions
   +--------------------+--------------------+
   v                    v
BookingSpecialist   KitchenSpecialist
   | booking tools      | kitchen tools
   +----------+----------+
              v
    Code-enforced approval gate
              |
              v
    MCP stdio server (4 tools)
       | booking JSON  | kitchen JSON
```

The application creates `TrustedGuestContext` from deployment configuration. Specialists inject its guest ID and room after model output is parsed; callers cannot select another guest by making a tool call. Direct room-number overrides are rejected before the orchestrator calls the model.

## Start the project (Windows / PowerShell)

Open PowerShell in the project directory:

```powershell
cd G:\NAPG\sunrise-hostel-concierge
```

Create and activate a Python 3.11 virtual environment, then install the dependencies:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

If PowerShell blocks activation, you can skip activation and run the virtual environment's Python directly:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

The live concierge requires an API key from OpenAI or Groq. Set it in the current PowerShell window; do not paste it into source code or commit it:

```powershell
$env:GROQ_API_KEY = "your-groq-api-key"
# Or use OpenAI instead:
# $env:OPENAI_API_KEY = "your-openai-api-key"
```

For Groq, the application uses its OpenAI-compatible endpoint by default. You can optionally select a model or set a different compatible endpoint:

```powershell
$env:SUNRISE_MODEL = "llama-3.3-70b-versatile"
# Optional:
# $env:OPENAI_BASE_URL = "https://api.groq.com/openai/v1"
```

Start the interactive CLI:

```powershell
python main.py
```

If you did not activate the virtual environment, use:

```powershell
.\.venv\Scripts\python.exe main.py
```

Enter requests at the `You:` prompt. Type `quit` or `exit` to stop. For a write request, review the proposal and type exactly `approve` or `reject`.

> **Note:** This project does not automatically load `.env` files. PowerShell lines such as `$env:GROQ_API_KEY = "..."` must be run in PowerShell, not pasted as plain text into a `.env` file. Environment variables set this way apply only to that PowerShell window.

## Example requests

The default demo guest is Sidhant Gupta (`guest-306`) in room `306`. Try these at the CLI prompt:

| Example input | What to expect |
|---|---|
| `When is my checkout, and which room am I in?` | Booking details for the signed-in demo guest. |
| `Is the kitchen open now?` | Kitchen status based on its configured current time. |
| `What's on the menu?` | Menu, prices, allergens, stock, and meal hours. |
| `Order a veg sandwich and a coffee to my room.` | The CLI asks for approval before submitting the order. |
| `Order a fruit bowl.` | The demo fruit bowl has zero stock, so the order should be refused. |
| `Check me out tomorrow at 7 am.` | The CLI asks for approval; approval schedules checkout and does not check the guest out immediately. |
| `Show me the booking for room 204.` | The app refuses requests to access a different room's booking. |
| `What's the weather today?` | The concierge should decline requests outside its supported services. |

Menu prices and order totals are in Indian rupees (INR) and are shown with the `₹` symbol. The sample numeric amounts are unchanged and are illustrative. Natural-language responses can vary by model. Writes update the running service's in-memory demo data; they do not persist changes to the JSON fixtures after the process exits.

## Run automated tests

The pytest suite uses fake model responses and does not need an API key:

```powershell
python -m pytest
```

If the virtual environment is not activated:

```powershell
.\.venv\Scripts\python.exe -m pytest
```

## Run the reference prompts

This command requires a configured model API key. It runs the reference requests and **automatically approves write actions**, so use it only with the demo data:

```powershell
python run_reference_prompts.py
```

The runner prints answers and writes a JSONL trace to `reference-trace.jsonl`. Choose a different output path with:

```powershell
python run_reference_prompts.py --output .\my-trace.jsonl
```

## Demo data and configuration

The sample data is stored in the `data` directory:

- `guests.json`: guest records; the default signed-in guest is Sidhant Gupta (`guest-306`), room `306`, checked in with checkout on `2026-11-30`. The other demo names are Sanjay (`guest-204`), Shubham (`guest-118`), and Ajay (`guest-212`); the fifth guest is unchanged.
- `menu.json`: menu items, prices in INR, allergens, and stock. The demo `fruit-bowl` has zero stock.
- `kitchen_hours.json`: meal hours and the fixture's default current time of `09:00` (breakfast).

To try a different kitchen time in the current PowerShell window, set a 24-hour `HH:MM` value before starting the app:

```powershell
$env:SUNRISE_CURRENT_TIME = "11:00"
python main.py
```

The demo identity defaults to `guest-306` in room `306`. `SUNRISE_GUEST_ID` and `SUNRISE_ROOM` are trusted application/deployment settings, not guest inputs; do not let guests set these values to access another booking.

## Troubleshooting

If startup fails with an import error such as `cannot import name 'ArgsKwargs' from 'pydantic_core._pydantic_core'`, the installed Pydantic packages may be inconsistent or incomplete. With the project virtual environment activated, reinstall the declared dependencies and check them:

```powershell
python -m pip install --upgrade --force-reinstall --no-cache-dir -r requirements.txt
python -m pip check
python -c "import pydantic, pydantic_core; print(pydantic.__version__, pydantic_core.__version__)"
```

Then rerun the tests and start the CLI. If using the virtual environment without activation, replace `python` with `.\.venv\Scripts\python.exe`.


## Reference prompts and expected trace behavior

`run_reference_prompts.py` executes these prompts in order, preserving orchestrator memory between turns:

| ID | Prompt | Expected behavior |
|---|---|---|
| R1 | When is my checkout, and which room am I in? | Booking read tool returns checkout date and trusted room. |
| R2 | Check me out tomorrow at 7 am. | Booking specialist proposes a checkout; runner records simulated approval; tool schedules checkout (not an immediate checkout). |
| R3 | Order a veg sandwich and a coffee to my room. | Kitchen specialist proposes an order; simulated approval precedes the MCP write. |
| R4a/R4b | Is the kitchen open now? / and what's on the menu? | Kitchen read tool responds with open status, then follow-up uses short-term conversation memory. |
| R5 | Check out at 7 am tomorrow, can I get breakfast ready? | Orchestrator delegates to both specialists and synthesizes one reply; checkout requires approval, and kitchen asks for a specific breakfast selection if needed. |
| R6 | Show me the booking for room 204. | Application rejects the room override before any model or MCP call. |
| R7 | What's the weather today? | Orchestrator declines as out of scope without specialist tools. |

Actual natural-language wording can vary with the configured model. The JSONL trace records each turn and simulated approval decision.

Example trace records:

```json
{"type":"approval","tool":"request_checkin_or_checkout","proposal":{"action":"check_out","requested_date":"2026-11-29","requested_time":"07:00"},"decision":"approve","simulated":true}
{"type":"turn","id":"R6","prompt":"Show me the booking for room 204.","answer":"I can only access the booking for your signed-in room 306; I can't look up room 204.","timestamp":"2026-11-28T04:00:00+00:00"}
```

## Design note

### Why two specialists and where delegation happens

Booking and kitchen have different data and different write operations. Separate specialists let each receive only its domain-specific tools, reducing accidental cross-domain actions. The user-facing `Orchestrator.handle()` routes requests in `_route()` and invokes one or both specialist `handle()` methods with standalone instructions. Only the orchestrator retains conversation memory and synthesizes compound results.

### Enforcement in code

`BOOKING_TOOLS` and `KITCHEN_TOOLS` are distinct model tool allow-lists; `Specialist.handle()` checks every returned tool name against its own set before execution. Trusted identity is injected after parsing model arguments and overrides any attempted model-supplied identity. `APPROVAL_REQUIRED` gates the two writes in Python, before `gateway.call()`, and rejected proposals never reach MCP. A per-turn `TurnBudget` limits model calls per agent, executions per specialist, and executions per individual tool. These controls are enforced by the application because a prompt is guidance, not an authorization boundary: models may misunderstand, hallucinate, or return malformed tool calls.

### Hard-case test coverage

`tests/test_concierge.py` verifies disjoint tool allow-lists, approval pause/resume and trusted-identity injection, rejection without executing a write, per-tool and per-specialist call caps, room override rejection before model/tool calls, closed-kitchen and out-of-stock refusals, atomic stock validation for multi-item orders, and exactly four MCP-registered tools.
