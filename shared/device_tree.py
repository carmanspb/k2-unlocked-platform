# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Parse the same flattened device tree in the kernel audit and stock trial."""
import struct


def tree_nodes(data, start, end, strings, strings_end, string_size):
    stack, nodes, properties, ended = [], set(), {}, False
    position = start
    while position + 4 <= end:
        token = struct.unpack_from('>I', data, position)[0]
        position += 4
        if token == 1:
            stop = data.find(b'\0', position, end)
            if stop < 0 or len(stack) >= 64:
                raise ValueError('Invalid stock device-tree node')
            name = data[position:stop].decode('ascii')
            if '/' in name or (not stack and (name or nodes)) or (stack and not name):
                raise ValueError('Invalid stock device-tree path')
            stack.append(name)
            path = '/'.join(stack) or '/'
            if path in nodes:
                raise ValueError('Duplicate stock device-tree node')
            nodes.add(path)
            position = (stop + 4) & ~3
        elif token == 2:
            if not stack:
                raise ValueError('Unbalanced stock device tree')
            stack.pop()
        elif token == 3:
            if not stack or position + 8 > end:
                raise ValueError('Invalid stock device-tree property')
            length, index = struct.unpack_from('>II', data, position)
            position += 8
            stop = data.find(b'\0', strings + index, strings_end)
            if index >= string_size or stop < 0 or position + length > end:
                raise ValueError('Stock property exceeds its block')
            name = data[strings + index:stop].decode('ascii')
            key = ('/'.join(stack) or '/', name)
            if not name or key in properties:
                raise ValueError('Duplicate or empty stock property')
            properties[key] = data[position:position + length].hex()
            position = (position + length + 3) & ~3
        elif token == 9:
            if stack or not nodes or any(data[position:end]):
                raise ValueError('Invalid stock device-tree terminator')
            ended = True
            break
        elif token != 4:
            raise ValueError('Invalid stock device-tree token')
    if not ended:
        raise ValueError('Incomplete stock device tree')
    return nodes, properties


def tree_description(data):
    """Parse bounded FDT properties/reservations without retaining layout padding."""
    if not 40 <= len(data) <= 2 * 1024 * 1024:
        raise ValueError('Stock device tree size is invalid')
    magic, total, start, strings, reserve, version, compatible, cpu, string_size, structure_size = struct.unpack_from('>10I', data)
    end, strings_end = start + structure_size, strings + string_size
    if (magic != 0xd00dfeed or total != len(data) or version != 17 or compatible not in (16, 17)
            or not 40 <= reserve < start or reserve % 8 or start % 4
            or not start < end <= strings <= strings_end <= total):
        raise ValueError('Stock device tree layout is invalid')
    reservations = []
    position = reserve
    while position + 16 <= start:
        address, size = struct.unpack_from('>QQ', data, position)
        position += 16
        if not address and not size:
            break
        reservations.append([address, size])
    else:
        raise ValueError('Unterminated stock memory reservations')
    nodes, properties = tree_nodes(data, start, end, strings, strings_end, string_size)
    return {'boot_cpu': cpu, 'reservations': reservations, 'nodes': sorted(nodes),
            'properties': [[path, name, value] for (path, name), value in sorted(properties.items())]}
