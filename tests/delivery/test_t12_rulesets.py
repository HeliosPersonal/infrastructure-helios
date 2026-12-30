import importlib.util
from pathlib import Path

import unittest

PATH = Path(__file__).parent / 'live/rulesets/render.py'
spec = importlib.util.spec_from_file_location('t12_rulesets', PATH)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def inputs():
    return {'app_id': 123, 'required_checks': [{'context': 'build', 'integration_id': 456}], 'non_olympus_bypass_actors': []}


class T12RulesetTests(unittest.TestCase):
    def test_render_separates_app_bypass_from_required_checks(self):
        result = module.render(inputs())
        pr = result['olympus-main-pull-request.json']
        checks = result['olympus-main-checks.json']
        scope = result['olympus-app-branch-scope.json']
        assert pr['bypass_actors'] == [{'actor_type': 'Integration', 'actor_id': 123, 'bypass_mode': 'pull_request'}]
        assert checks['bypass_actors'] == []
        assert checks['rules'][0]['parameters'] == {'strict_required_status_checks_policy': True, 'required_status_checks': [{'context': 'build', 'integration_id': 456}]}
        assert all(item['enforcement'] == 'active' for item in result.values())
        assert scope['conditions']['ref_name'] == {'include': ['~ALL'], 'exclude': ['refs/heads/olympus/*', 'refs/heads/olympus/**/*', 'refs/heads/main']}
        assert {rule['type'] for rule in scope['rules']} == {'creation', 'update', 'deletion'}


    def test_invalid_inputs_rejected(self):
        for change in [
        {'app_id': None}, {'required_checks': []}, {'required_checks': [{'context': ''}]},
        {'required_checks': [{'context': 'build', 'integration_id': None}]},
        {'non_olympus_bypass_actors': [{'actor_type': 'Integration', 'actor_id': 123, 'bypass_mode': 'always'}]},
        {'non_olympus_bypass_actors': [{'actor_type': 'DeployKey', 'actor_id': None, 'bypass_mode': 'pull_request'}]},
    ]:
            value = inputs()
            value.update(change)
            with self.assertRaises(ValueError):
                module.render(value)


if __name__ == "__main__":
    unittest.main()
