"""Indexable turning inserts: each fits its holder and suits the part.

A turning tool that names a ``holder`` and an ``insert`` (shop tool records,
resolved by the plan reader) is checked twice. The insert's ISO designation
must begin with one of the seats the holder lists in ``inserts`` (shape,
relief, tolerance, type, size and thickness, as ``CCMT09T3``), so a holder is
never loaded with an insert it cannot clamp. Every operation cutting with it
must turn its ``turning_material`` (``materials.resolve``: the operation's,
else its setup's, else the plan's), which must be one of the insert's
``materials``: an aluminium grade is not run on steel, nor a steel grade on
brass. Material names are the turning config's.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from prechips import materials
from prechips.checks import CheckError

if TYPE_CHECKING:
    from prechips.traveler import LoadedPlan


def check(plan: LoadedPlan, config: dict) -> None:
    tools = {tool["id"]: tool for tool in plan.data["tools"]}
    for tool in tools.values():
        if "insert" not in tool:
            continue
        holder, insert = tool["holder"], tool["insert"]
        insert_where = f"shop.tools.{insert['key']}"
        for name in insert["materials"]:
            if name not in config["materials"]:
                raise CheckError(
                    f"{insert_where}.materials: {name!r} is not a configured material"
                )
        if not any(insert["iso"].startswith(seat) for seat in holder["inserts"]):
            raise CheckError(
                f"tool {tool['id']!r}: insert {insert['iso']} ({insert['key']}) "
                f"does not fit holder {holder['key']!r}, which takes "
                f"{', '.join(holder['inserts'])}"
            )
    number = 0
    for setup_number, setup in enumerate(plan.data["setups"], 1):
        for operation in setup["operations"]:
            number += 10
            tool = tools.get(operation.get("tool"))
            if tool is None or "insert" not in tool:
                continue
            insert = tool["insert"]
            where = (
                f"setup {setup_number} ({setup.get('title', 'untitled')}), Op {number}"
            )
            material = materials.resolve(
                "turning_material", plan.data, setup, operation
            )
            if material is None:
                raise CheckError(
                    f"{where}: tool {tool['id']!r} carries an insert, so its "
                    "operation, setup or plan declares turning_material"
                )
            if material not in insert["materials"]:
                raise CheckError(
                    f"{where}: insert {insert['iso']} ({insert['key']}) is for "
                    f"{', '.join(insert['materials'])}, not {material}"
                )
