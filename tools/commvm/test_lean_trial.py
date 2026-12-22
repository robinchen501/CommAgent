import unittest
from lean_trial import lean, PACKAGES


class Trial(unittest.TestCase):
    def setUp(self):
        self.states = dict(zip(PACKAGES, [0, 1, 2, 3, 4]))
        self.original = self.states.copy()
        self.changes = []

    def shell(self, cmd):
        if cmd == 'pm list packages':
            return '\n'.join('package:' + p for p in ('android', *PACKAGES))
        if cmd.startswith('getprop '):
            return '1' if cmd.endswith('qemu') else '35'
        pkg = cmd.split()[-1]
        if cmd.startswith('dumpsys'):
            return ' User 0: installed=true enabled=%d' % self.states[pkg]
        self.changes.append(cmd)
        self.states[pkg] = {'disable-user': 3, 'default-state': 0, 'enable': 1}[cmd.split()[1]]

    def test_restore_after_failure(self):
        with self.assertRaises(TimeoutError):
            with lean(self.shell, lambda: None) as count:
                self.assertEqual(count, 2)
                self.assertEqual(list(self.states.values()), [3, 3, 2, 3, 4])
                raise TimeoutError
        self.assertEqual(self.states, self.original)
        self.assertEqual(len(self.changes), 4)

    def test_protect_intercom(self):
        def installed(cmd):
            if cmd == 'pm list packages':
                return self.shell(cmd) + '\npackage:com.ifengyu.intercom'
            return self.shell(cmd)
        with self.assertRaises(RuntimeError), lean(installed, lambda: None):
            self.fail()
        self.assertEqual(self.changes, [])

    def test_refuse_unknown_device(self):
        def reject():
            raise RuntimeError('unknown device')
        with self.assertRaises(RuntimeError), lean(self.shell, reject):
            self.fail()
        self.assertEqual(self.changes, [])

    def test_partial_disable_rolls_back(self):
        def fail_at_second(cmd):
            if cmd == 'pm disable-user --user 0 ' + PACKAGES[1]:
                raise RuntimeError('package manager busy')
            return self.shell(cmd)
        with self.assertRaisesRegex(RuntimeError, 'busy'), lean(fail_at_second, lambda: None):
            self.fail()
        self.assertEqual(self.states, self.original)

    def test_missing_state_blocks_changes(self):
        def invalid(cmd):
            if cmd.startswith('dumpsys'):
                return 'User 1: installed=true enabled=0'
            return self.shell(cmd)
        with self.assertRaises(ValueError), lean(invalid, lambda: None):
            self.fail()
        self.assertEqual(self.changes, [])

    def test_extended_profile_safety_and_restore(self):
        from lean_trial import EXTENDED_PACKAGES
        self.assertTrue(set(PACKAGES).issubset(set(EXTENDED_PACKAGES)))
        self.assertEqual(len(EXTENDED_PACKAGES), len(set(EXTENDED_PACKAGES)))
        for protected in ('android', 'com.android.systemui', 'com.ifengyu.intercom'):
            self.assertNotIn(protected, EXTENDED_PACKAGES)
        states = {p: 0 for p in EXTENDED_PACKAGES}
        orig = states.copy()
        def ext_shell(cmd):
            if cmd == 'pm list packages':
                return '\n'.join('package:' + p for p in ('android', *EXTENDED_PACKAGES))
            if cmd.startswith('getprop '):
                return '1' if cmd.endswith('qemu') else '35'
            pkg = cmd.split()[-1]
            if cmd.startswith('dumpsys'):
                return ' User 0: installed=true enabled=%d' % states[pkg]
            states[pkg] = {'disable-user': 3, 'default-state': 0, 'enable': 1}[cmd.split()[1]]
        with lean(ext_shell, lambda: None, packages=EXTENDED_PACKAGES) as count:
            self.assertEqual(count, len(EXTENDED_PACKAGES))
            self.assertTrue(all(v == 3 for v in states.values()))
        self.assertEqual(states, orig)
