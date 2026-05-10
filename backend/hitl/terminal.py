import asyncio

from models import HitlBulletsBlock, HitlDecision, HitlKvBlock, HitlRequest, HitlStoriesBlock, HitlTextBlock

_BOLD = "\033[1m"
_CYAN = "\033[36m"
_YELLOW = "\033[33m"
_RED = "\033[31m"
_RESET = "\033[0m"
_LINE = "─" * 60


async def terminal_hitl_prompt(request: HitlRequest) -> HitlDecision:
    print(f"\n{_BOLD}{_CYAN}{_LINE}{_RESET}")
    print(f"{_BOLD}{_CYAN} 👤 HUMAN REVIEW REQUIRED — {request.agent}{_RESET}")
    print(f"{_CYAN}{_LINE}{_RESET}")
    print(f" {_BOLD}Reason:{_RESET} {request.reason}")
    for block in request.blocks:
        if block.title:
            print(f" {_BOLD}{block.title}:{_RESET}")
        if isinstance(block, HitlKvBlock):
            for item in block.items:
                value = item.value
                if "\n" in value:
                    print(f"   {_BOLD}{item.key}:{_RESET}")
                    for line in value.splitlines():
                        print(f"     {line}")
                else:
                    print(f"   {_BOLD}{item.key}:{_RESET} {value}")
        elif isinstance(block, HitlTextBlock):
            for line in block.body.splitlines() or [""]:
                print(f"   {line}")
        elif isinstance(block, HitlBulletsBlock):
            for item in block.items:
                print(f"   • {item}")
        elif isinstance(block, HitlStoriesBlock):
            for i, s in enumerate(block.stories, 1):
                num = s.issue_number or i
                print(f"   #{num} {s.title}")
                if s.description:
                    print(f"      {s.description}")
                for c in s.acceptance_criteria:
                    print(f"      • {c}")
    print(f"{_CYAN}{_LINE}{_RESET}")
    for i, opt in enumerate(request.options, 1):
        print(f"  {_BOLD}[{i}]{_RESET} {_YELLOW}{opt.label}{_RESET} — {opt.description}")
    print(f"{_CYAN}{_LINE}{_RESET}")

    loop = asyncio.get_running_loop()
    while True:
        try:
            raw = await loop.run_in_executor(
                None, lambda: input(f" {_BOLD}Choice [1-{len(request.options)}]:{_RESET} ").strip()
            )
        except (EOFError, KeyboardInterrupt):
            print(f"\n{_YELLOW}[HITL] No input received — defaulting to option 1.{_RESET}")
            raw = "1"
        if raw.isdigit() and 1 <= int(raw) <= len(request.options):
            choice = int(raw)
            label = request.options[choice - 1].label
            guidance = None
            if request.guidance_prompt and "guidance" in label.lower():
                try:
                    guidance = await loop.run_in_executor(
                        None, lambda: input(f" {_BOLD}{request.guidance_prompt}:{_RESET} ").strip()
                    )
                except (EOFError, KeyboardInterrupt):
                    guidance = ""
            print(f"{_CYAN}{_LINE}{_RESET}")
            print(f" {_BOLD}Decision:{_RESET} [{choice}] {_YELLOW}{label}{_RESET}")
            if guidance:
                print(f" {_BOLD}Guidance:{_RESET} {guidance}")
            print(f"{_CYAN}{_LINE}{_RESET}\n")
            return HitlDecision(
                return_to=request.return_to,
                agent=request.agent,
                reason=request.reason,
                choice=choice,
                label=label,
                guidance=guidance,
            )
        print(f"  {_RED}Invalid choice. Enter a number between 1 and {len(request.options)}.{_RESET}")
