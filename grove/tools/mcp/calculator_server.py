"""A small MCP server with one tool: exact maths. Grove's first (demo) connector.

Language models often get arithmetic wrong ("18% of 2,450", "split ₹3,870 four ways"), so
Grove hands the sum to this server. It also shows how any MCP server plugs into Grove: it is
listed in config/connectors.yaml and started by Grove as a subprocess.

Run it by hand to try it: uv run python -m grove.tools.mcp.calculator_server
"""

import ast
import operator
from collections.abc import Callable

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

MAX_EXPRESSION_LENGTH = 200
# Stops sums like 9**9**9 that would take forever and fill the memory.
MAX_POWER = 100
MAX_RESULT_DIGITS = 12
CALCULATE_DESCRIPTION = (
    "Work out a maths expression exactly. Use it for any sum with real numbers instead of "
    "doing it yourself. Supports + - * / // % ** and brackets. Write percentages as "
    "multiplication: 18% of 2450 is 0.18 * 2450."
)

BINARY_OPERATORS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
UNARY_OPERATORS: dict[type[ast.unaryop], Callable[[float], float]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


class CalculationError(ToolError):
    """The expression is not plain maths, or cannot be worked out.

    A ToolError, so the MCP server sends this message to Grove; other errors are hidden.
    """


def evaluate(expression: str) -> float:
    """Work out a maths expression; only numbers, operators and brackets are allowed."""
    if len(expression) > MAX_EXPRESSION_LENGTH:
        raise CalculationError(f"The expression is longer than {MAX_EXPRESSION_LENGTH} characters.")
    try:
        tree = ast.parse(expression.replace(",", ""), mode="eval")
    except SyntaxError as error:
        raise CalculationError(f"{expression!r} is not a maths expression.") from error
    try:
        return evaluate_node(tree.body)
    except ZeroDivisionError as error:
        raise CalculationError("Division by zero.") from error
    except OverflowError as error:
        raise CalculationError("The result is too big to work out.") from error


def evaluate_node(node: ast.expr) -> float:
    """Work out one part of the expression tree; anything but maths is refused."""
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        # Floats overflow quickly and cleanly; huge whole numbers would grow without limit.
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and type(node.op) in UNARY_OPERATORS:
        return UNARY_OPERATORS[type(node.op)](evaluate_node(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in BINARY_OPERATORS:
        left, right = evaluate_node(node.left), evaluate_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > MAX_POWER:
            raise CalculationError(f"Powers above {MAX_POWER} are not allowed.")
        return BINARY_OPERATORS[type(node.op)](left, right)
    raise CalculationError("Only numbers, + - * / // % ** and brackets are allowed.")


def format_number(value: float) -> str:
    """Write a result without float noise: 441.0 → 441, 0.1 + 0.2 → 0.3."""
    if value.is_integer():
        return str(int(value))
    return f"{value:.{MAX_RESULT_DIGITS}g}"


server = MCPServer("calculator", instructions="Exact maths for Grove.")


@server.tool(description=CALCULATE_DESCRIPTION, annotations=ToolAnnotations(read_only_hint=True))
def calculate(expression: str) -> str:
    """Work out a maths expression and return the result."""
    return f"{expression} = {format_number(evaluate(expression))}"


if __name__ == "__main__":
    server.run()
