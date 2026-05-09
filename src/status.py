from termcolor import colored
import sys

def _safe_print(text: str, color: str) -> None:
    """Prints text safely, handling potential encoding errors."""
    try:
        print(colored(text, color))
    except UnicodeEncodeError:
        # Fallback for environments that don't support emojis/unicode fully
        try:
            # Strip emojis manually or just print without colored if needed
            ascii_text = text.encode('ascii', 'ignore').decode('ascii')
            print(ascii_text)
        except:
            pass

def error(message: str, show_emoji: bool = True) -> None:
    emoji = "❌" if show_emoji else ""
    _safe_print(f"{emoji} {message}", "red")

def success(message: str, show_emoji: bool = True) -> None:
    emoji = "✅" if show_emoji else ""
    _safe_print(f"{emoji} {message}", "green")

def info(message: str, show_emoji: bool = True) -> None:
    emoji = "ℹ️" if show_emoji else ""
    _safe_print(f"{emoji} {message}", "magenta")

def warning(message: str, show_emoji: bool = True) -> None:
    emoji = "⚠️" if show_emoji else ""
    _safe_print(f"{emoji} {message}", "yellow")

def question(message: str, show_emoji: bool = True) -> str:
    emoji = "❓" if show_emoji else ""
    prompt = colored(f"{emoji} {message}", "magenta")
    try:
        return input(prompt)
    except UnicodeEncodeError:
        return input(f"? {message}")
