from usend import sendto


def test_unmounted_partitions_listed_but_system_ones_skipped():
    def part(name, **kw):
        base = {"name": name, "type": "part", "fstype": "ntfs", "size": 5_000_000_000}
        return {**base, **kw}

    tree = {"blockdevices": [
        {"name": "sda", "type": "disk", "tran": "sata", "children": [
            part("sda1", label="EFI", fstype="vfat"),
            part("sda2", label="Data"),
            part("sda3", mountpoint="/"),
            part("sda4", fstype="swap"),
        ]},
        {"name": "sdb", "type": "disk", "tran": "usb", "rm": True,
         "children": [part("sdb1", label="Pendrive", size=100_000_000)]},
    ]}
    found = {i["name"]: i["removable"] for i in sendto._unmounted_from(tree)}
    assert found == {"Data": False, "Pendrive": True}
