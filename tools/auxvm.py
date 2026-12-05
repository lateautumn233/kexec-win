#!/usr/bin/env python3
"""The AuxiliaryOS test VM (docs/plan.md K0), visible in the DroidVM app.

  auxvm.py create      add "kexec-win AuxOS test": the winf2fs VHDX boot test VM's settings (simplefb display,
                       CPUs, memory) with boot protocol linux = crosvm loads AuxOS directly, no edk2
  auxvm.py push        copy build-crosvm/{kernel.kern,initramfs.cpio} to the phone
  auxvm.py cmdline [TEXT]   set the AuxOS command line
  auxvm.py serial [PORT]    serial log (sbsa1 = console, or serial1)
  auxvm.py dtb         pull the device tree crosvm generated (tmp/crosvm.dtb, and .dts)
  auxvm.py run CMD [-t SEC]  type CMD into the console shell (logged in as root first) and print its output
  auxvm.py winboot [-r] [-8]  log in, stop the desktop, map /vhd/pe.vhdx (vhdmap), mount its ESP and run bootmgr
                       in an EFI Runtime (-r: start the VM first); then follow the log
  auxvm.py start|stop|status|delete

bootdisk.img is shared with the Windows VM and the winf2fs VHDX boot test VM: start refuses while either runs.
Reuses ~/winf2fs/tools/bootvm.py (and its vmdisk/ios helpers) for the daemon IPC.
"""
import argparse
import importlib.util
import json
import subprocess
import sys
import uuid
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('bootvm', Path.home() / 'winf2fs/tools/bootvm.py')
bootvm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bootvm)
ios, su, vmdisk = bootvm.ios, bootvm.su, bootvm.vmdisk

TEST_VM_ID = bootvm.VM_ID                     # winf2fs VHDX boot test
VM_ID = str(uuid.uuid5(uuid.NAMESPACE_DNS, 'kexec-win-auxos.droidvm'))
NAME = 'kexec-win AuxOS test'
FOLDER = '/data/media/0/DroidVM/kexec-win'
BUILD = ROOT / 'AuxiliaryOS/build-crosvm'
DTB = FOLDER + '/crosvm.dtb'


def vms():
    return json.loads(su(f'cat {ios.APP}/files/vms.json'))['vms']


def apply(op, vm):
    ipc = ios.Ipc()
    status = ipc.call('vm_config_status')
    reply = ipc.call('vm_config_apply', revision=status['revision'], operations=[{'op': op, 'config': vm}])
    print(op, reply.get('success'), reply.get('message', ''), reply.get('error', ''))
    if not reply.get('success'):
        raise SystemExit(1)


def create(cmdline):
    if any(v['id'] == VM_ID for v in vms()):
        raise SystemExit(f'already there: {VM_ID}')
    base = next(v for v in vms() if v['id'] == TEST_VM_ID)
    vm = json.loads(json.dumps(base))
    vm.update(id=VM_ID, name=NAME, auto_up=False, networks=[], disks=[], peripherals=[],
              vpu_enabled=False, vpu_codec_enabled=False,
              extra_options=['--block', bootvm.DISK + ',lock=false', '--dump-device-tree-blob', DTB])
    vm['boot']['protocol'] = 'linux'
    vm['boot']['linux'].update(source='manual', kernel=FOLDER + '/kernel.kern',
                               initrd=FOLDER + '/initramfs.cpio', cmdline=cmdline)
    apply('create', vm)


def set_cmdline(cmdline):
    vm = next(v for v in vms() if v['id'] == VM_ID)
    vm['boot']['linux']['cmdline'] = cmdline
    apply('replace', vm)


def push():
    su(f'mkdir -p {FOLDER}')
    for name in ('kernel.kern', 'initramfs.cpio'):
        tmp = f'/data/local/tmp/kexec-win-{name}'
        ios.adb('push', str(BUILD / name), tmp, timeout=300)
        print(su(f'mv {tmp} {FOLDER}/{name} && sha256sum {FOLDER}/{name}').strip())


def dtb():
    out = ROOT / 'tmp'
    out.mkdir(exist_ok=True)
    su(f'cp {DTB} /data/local/tmp/kexec-win.dtb && chmod 644 /data/local/tmp/kexec-win.dtb')
    ios.adb('pull', '/data/local/tmp/kexec-win.dtb', str(out / 'crosvm.dtb'))
    dts = subprocess.run(['dtc', '-q', '-I', 'dtb', '-O', 'dts', str(out / 'crosvm.dtb')],
                         check=True, capture_output=True, text=True).stdout
    (out / 'crosvm.dts').write_text(dts)
    print(out / 'crosvm.dts')


def console_log(port='sbsa1'):
    import re
    text = su(f'cat {ios.APP}/cache/console_{VM_ID}_{port}.log', check=False)
    return re.sub(r'\x1b\[[0-9;=?]*[A-Za-z]', '', text).replace('\r', '')


def write(data):
    import time
    for _ in range(10):         # the stream is only writable once the console is attached
        reply = ios.Ipc().call('vm_console_write', vm_id=VM_ID, stream='sbsa1', data=data)
        if reply.get('success'):
            return
        time.sleep(2)
    if not reply.get('success'):
        raise SystemExit(f'console write: {reply}')


def run(cmd, timeout):
    import time
    marker = f'__KW{int(time.time() * 1000)}__'
    before = len(console_log())
    # the marker is split in the typed line so only the echo of its output matches
    write(f'{cmd}; echo {marker[:4]}""{marker[4:]} $?\r')
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(1)
        log = console_log()[before:]
        at = log.find(marker + ' ')
        if at >= 0:
            out = log[:at].split('\n', 1)[1] if '\n' in log[:at] else ''
            print(out.rstrip())
            print('exit', log[at + len(marker):].split()[0])
            return
    print(console_log()[before:])
    raise SystemExit('timeout')


def wait_for(text, since, timeout):
    import time
    deadline = time.time() + timeout
    while time.time() < deadline:
        if text in console_log()[since:]:
            return True
        time.sleep(1)
    return False


WINBOOT = [
    'killall -STOP desktop-session; killall -TERM window-manager notificationd assistive desktop-shell; sleep 1',
    'vhdmap -v 16 /dev/vda2 /vhd/pe.vhdx',
    'mkdir -p /mnt/esp && mount -t vfat -o ro /dev/dm-02 /mnt/esp',
    'efi create --pages 4096 --execution {execution}',
]


def winboot(restart, follow, f8=False, keys=None, execution='el0'):
    import time
    if restart:
        control('stop')
        time.sleep(3)
        ipc = ios.Ipc()
        for attempt in range(6):
            if ipc.call('vm_start', vm_id=VM_ID).get('success'):
                break
            print('start refused, retrying')
            time.sleep(6)       # huge-page control and the old instance take a while to let go
        else:
            raise SystemExit('cannot start')
        time.sleep(15)          # the old console log stays until crosvm reopens it
    since = 0 if restart else len(console_log())
    if not wait_for('login:', since, 90):
        raise SystemExit('no login prompt')
    write('root\r')
    time.sleep(3)
    for cmd in WINBOOT:
        run(cmd.format(execution=execution), 120)
    since = len(console_log())
    write('efi run --runtime 2 /mnt/esp/EFI/Boot/bootaa64.efi &\r')
    if f8:
        # A function key is ESC and its digit over EMS; the menu only counts down
        # for a few seconds, and the console echoes every character twice, so just
        # keep pressing F8 while the boot manager could be listening.
        sequence = keys.encode().decode('unicode_escape') if keys else '\x1b[19~'
        for _ in range(20):
            time.sleep(1)
            write(sequence)
        time.sleep(5)
        print('--- after F8 ---')
        print(console_log()[since:][-4000:])
    end = time.time() + follow
    while time.time() < end:
        time.sleep(5)
    log = console_log()[since:]
    (ROOT / 'tmp').mkdir(exist_ok=True)
    (ROOT / 'tmp/winboot.log').write_text(log)
    print(log[-6000:])


def control(cmd):
    ipc = ios.Ipc()
    r = bootvm.row(ipc, VM_ID)
    if cmd == 'status':
        print(r.get('state') if r else 'missing', VM_ID)
        return
    if not r:
        raise SystemExit('not created')
    if cmd == 'start':
        bootvm.require_stopped(ipc, vmdisk.VM_ID, TEST_VM_ID)
    print(cmd, ipc.call('vm_' + cmd, vm_id=VM_ID).get('success'))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    sub.add_parser('create').add_argument('cmdline', nargs='?', default='')
    sub.add_parser('cmdline').add_argument('cmdline', nargs='?', default='')
    sub.add_parser('serial').add_argument('port', nargs='?', default='sbsa1')
    r = sub.add_parser('run')
    r.add_argument('command')
    r.add_argument('-t', '--timeout', type=int, default=30)
    w = sub.add_parser('winboot')
    w.add_argument('-r', '--restart', action='store_true')
    w.add_argument('-f', '--follow', type=int, default=90)
    w.add_argument('-8', '--f8', action='store_true')
    w.add_argument('-k', '--keys', help=r'what to type instead of the VT100 F8 (\x1b[19~)')
    w.add_argument('-x', '--execution', default='el0', choices=['auto', 'el0', 'el1', 'native'],
                   help='EFI execution level for efi create (default el0)')
    for name in ('push', 'dtb', 'start', 'stop', 'status', 'delete'):
        sub.add_parser(name)
    args = p.parse_args()
    if args.cmd == 'create':
        create(args.cmdline)
    elif args.cmd == 'cmdline':
        set_cmdline(args.cmdline)
    elif args.cmd == 'run':
        run(args.command, args.timeout)
    elif args.cmd == 'winboot':
        winboot(args.restart, args.follow, args.f8, args.keys, args.execution)
    elif args.cmd == 'push':
        push()
    elif args.cmd == 'dtb':
        dtb()
    elif args.cmd == 'serial':
        bootvm.VM_ID = VM_ID
        bootvm.serial(args.port)
    else:
        control(args.cmd)


if __name__ == '__main__':
    main()
