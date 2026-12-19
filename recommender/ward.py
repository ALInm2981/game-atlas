"""Replay the archived GameFinder Ward result list using only its existing tree."""

import ast
import json
import re
import struct


def owners(value):
    if value is None:
        return -1
    try:
        return int(value)
    except (ValueError, TypeError):
        numbers = re.findall(r"\d+", str(value).replace(",", ""))
        return int(numbers[-1]) if numbers else -1


class Ward:
    def __init__(self, directory, steam_games):
        with (directory / "info_dataset.json").open(encoding="utf-8") as stream:
            records = json.load(stream)
        self.size = len(records)
        self.matches = [steam_games.get(int(row["appid"])) for row in records]
        self.leaves = {game: leaf for leaf, game in enumerate(self.matches) if game is not None}
        self.owner_keys = [owners(row.get("estimated_owners")) for row in records]
        self.children = []
        self.parent = [None] * (self.size * 2 - 1)
        with (directory / "linkage_matrix.npy").open("rb") as stream:
            if stream.read(8) != b"\x93NUMPY\x01\x00":
                raise ValueError("Expected the archived NumPy format version 1.0")
            length, = struct.unpack("<H", stream.read(2))
            header = ast.literal_eval(stream.read(length).decode("ascii"))
            if header != {"descr": "<f8", "fortran_order": False, "shape": (self.size - 1, 4)}:
                raise ValueError("Linkage shape, encoding or catalogue alignment differs from archive")
            for offset, (left, right, _, _) in enumerate(struct.iter_unpack("<dddd", stream.read())):
                node = self.size + offset
                left, right = int(left), int(right)
                self.children.append((left, right))
                self.parent[left] = self.parent[right] = node
        if len(self.children) != self.size - 1:
            raise ValueError("Linkage row count does not match the archive")

    def members(self, node):
        stack = [node]
        while stack:
            current = stack.pop()
            if current < self.size:
                yield current
            else:
                stack.extend(reversed(self.children[current - self.size]))

    def top(self, query, *, limit=10, exclude=()):
        leaf = self.leaves[query]
        old_members = {leaf}
        node = self.parent[leaf]
        results = []
        seen = {query, *exclude}
        while node is not None:
            members = set(self.members(node))
            added = list(members - old_members)[:100]
            added.sort(key=self.owner_keys.__getitem__, reverse=True)
            for member in added:
                game = self.matches[member]
                if game is not None and game not in seen:
                    results.append(game)
                    if len(results) == limit:
                        return results
                    seen.add(game)
            old_members = members
            node = self.parent[node]
        return results
