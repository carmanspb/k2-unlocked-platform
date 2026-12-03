# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Bound image geometry and virtual-tree padding before an offline boot test."""
import importlib.util
from pathlib import Path
import struct
import unittest
ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('stock_addresses',ROOT/'compatibility-check/developer/smoke-stock-addresses.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)


class StockAddressInputs(unittest.TestCase):
    def image(self,address=0x42800000):
        image=bytearray(4096);image[:8]=b'ANDROID!'
        kernel=b'kernel-fixture';tree=bytearray(64);tree[:8]=struct.pack('>II',0xd00dfeed,len(tree))
        payload=kernel+tree
        struct.pack_into('<II',image,8,len(payload),0x40008000)
        struct.pack_into('<IQ',image,1648,96,address)
        image[2048:2048+len(payload)]=payload
        return bytes(image),kernel
    def test_old_and_new_header_addresses_are_available_for_comparison(self):
        for address in (0x41800000,0x42800000):
            image,kernel=self.image(address)
            length,entry,tree_size,fdt_size,actual=m.geometry(image,kernel)
            self.assertEqual((entry,tree_size,fdt_size,actual),(0x40008000,64,96,address))
            self.assertEqual(length,len(kernel)+64)
    def test_foreign_address_truncated_payload_and_unbounded_tree_are_rejected(self):
        image,kernel=self.image(0x43000000)
        with self.assertRaises(ValueError):m.geometry(image,kernel)
        image,kernel=self.image()
        with self.assertRaises(ValueError):m.geometry(image[:2050],kernel)
        bad=bytearray(image);struct.pack_into('<I',bad,1648,0xffffffff)
        with self.assertRaises(ValueError):m.geometry(bytes(bad),kernel)
    def test_padding_preserves_tree_bytes_and_exact_allocation(self):
        raw=struct.pack('>10I',0xd00dfeed,40,40,40,40,17,16,0,0,0)
        result=m.pad_tree(raw,64)
        self.assertEqual(len(result),64);self.assertEqual(struct.unpack_from('>I',result,4)[0],64)
        self.assertEqual(result[8:40],raw[8:]);self.assertEqual(result[40:],bytes(24))
        with self.assertRaises(ValueError):m.pad_tree(raw,32)
    def test_coprocessor_ranges_are_bounded_and_cannot_overlap(self):
        root='/reserved-memory';properties={(root,'#address-cells'):struct.pack('>I',1),(root,'#size-cells'):struct.pack('>I',1)}
        properties[(root+'/dsp','reg')]=struct.pack('>2I',0x42000000,0x100000)
        self.assertEqual(m.protected_regions(properties),[(0x42000000,0x100000)])
        properties[(root+'/overlap','reg')]=struct.pack('>2I',0x42000000,0x10000)
        with self.assertRaises(ValueError):m.protected_regions(properties)
        properties.pop((root+'/overlap','reg'));properties[(root+'/dsp','reg')]=struct.pack('>2I',0x43000000,0x1000)
        with self.assertRaises(ValueError):m.protected_regions(properties)


class RemotePackets(unittest.TestCase):
    class FakeSocket:
        def __init__(self,data):self.data=data;self.sent=[];self.calls=0
        def sendall(self,data):self.sent.append(data)
        def recv(self,count):
            self.calls+=1
            if self.calls>100:raise AssertionError('Unbounded EOF loop')
            data,self.data=self.data[:min(count,1)],self.data[min(count,1):]
            return data
    def remote(self,data):
        instance=m.Remote.__new__(m.Remote);instance.socket=self.FakeSocket(data);return instance
    def test_fragmented_packet_is_checksum_checked_and_acknowledged(self):
        instance=self.remote(b'+$OK#9a')
        self.assertEqual(instance.exchange('q'),b'OK');self.assertEqual(instance.socket.sent[-1],b'+')
    def test_truncated_or_bad_checksum_is_rejected(self):
        for data in (b'$OK#',b'$OK#9',b'$OK#00'):
            with self.subTest(data=data),self.assertRaises(ValueError):self.remote(data).exchange('q')
    def test_bounded_decompression_requires_a_linux_image(self):
        import gzip
        body=b'Linux version synthetic\0'+bytes(1024*1024)
        self.assertEqual(m.image_prefix(b'prefix'+gzip.compress(body)),body[:256])
        with self.assertRaises(ValueError):m.image_prefix(gzip.compress(bytes(1024*1024)))
