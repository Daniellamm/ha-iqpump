"""Check options construction on a read-only config_entry Home Assistant contract."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest

FLOW = Path(__file__).resolve().parents[1]/'custom_components'/'iqpump'/'config_flow.py'


class OptionsTest(unittest.TestCase):
    def test_framework_can_provide_the_entry(self):
        tree = ast.parse(FLOW.read_text())
        tree.body = [n for n in tree.body if isinstance(n,ast.ClassDef)]
        self.assertEqual({c.name for c in tree.body},{'IQPumpConfigFlow','IQPumpOptionsFlow'})

        class ConfigFlow:
            def __init_subclass__(cls, **kwargs):
                pass

        class OptionsFlow:
            @property
            def config_entry(self):
                return self._entry

        env = {'config_entries':SimpleNamespace(ConfigFlow=ConfigFlow, OptionsFlow=OptionsFlow),
               'DOMAIN':'iqpump','callback':lambda func:func}
        import __future__
        exec(compile(tree, str(FLOW), 'exec', flags=__future__.annotations.compiler_flag),env)
        example = object()
        flow = env['IQPumpConfigFlow'].async_get_options_flow(example)
        self.assertIsInstance(flow, OptionsFlow)
        flow._entry = example
        self.assertIs(flow.config_entry,example)
