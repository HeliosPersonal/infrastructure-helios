import importlib.util
import json
from pathlib import Path

import unittest

PATH = Path(__file__).parent / 'live/rulesets/render.py'
spec = importlib.util.spec_from_file_location('t12_rulesets', PATH)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def inputs():
    return {'app_id': 123, 'required_checks': [{'context': 'build', 'integration_id': 456}], 'non_olympus_bypass_actors': []}


DEPLOY_KEY = {'actor_type': 'DeployKey', 'actor_id': None, 'bypass_mode': 'always'}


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


    def test_release_deploy_key_passes_both_main_rules(self):
        value = inputs()
        value['release_bypass_actors'] = [DEPLOY_KEY]
        result = module.render(value)
        app = {'actor_type': 'Integration', 'actor_id': 123, 'bypass_mode': 'pull_request'}
        assert result['olympus-main-pull-request.json']['bypass_actors'] == [app, DEPLOY_KEY]
        assert result['olympus-main-checks.json']['bypass_actors'] == [DEPLOY_KEY]
        assert result['olympus-app-branch-scope.json']['bypass_actors'] == []


    def test_release_bypass_is_limited_to_a_deploy_key(self):
        for actor in [
            {'actor_type': 'Integration', 'actor_id': 123, 'bypass_mode': 'always'},
            {'actor_type': 'Integration', 'actor_id': 15368, 'bypass_mode': 'always'},
            {'actor_type': 'RepositoryRole', 'actor_id': 5, 'bypass_mode': 'always'},
        ]:
            value = inputs()
            value['release_bypass_actors'] = [actor]
            with self.assertRaises(ValueError):
                module.render(value)


    def test_nobody_rewrites_or_deletes_main(self):
        value = inputs()
        value['release_bypass_actors'] = [DEPLOY_KEY]
        history = module.render(value)['olympus-main-history.json']
        assert history['bypass_actors'] == []
        assert history['conditions']['ref_name'] == {'include': ['refs/heads/main'], 'exclude': []}
        assert {rule['type'] for rule in history['rules']} == {'non_fast_forward', 'deletion'}


    def test_restricted_main_takes_merges_only_from_admins_and_the_release(self):
        value = inputs()
        value['release_bypass_actors'] = [DEPLOY_KEY]
        assert 'olympus-main-merge.json' not in module.render(value)
        value['restrict_main_merge'] = True
        merge = module.render(value)['olympus-main-merge.json']
        admin = {'actor_type': 'OrganizationAdmin', 'actor_id': None, 'bypass_mode': 'always'}
        assert merge['bypass_actors'] == [admin, DEPLOY_KEY]
        assert merge['conditions']['ref_name'] == {'include': ['refs/heads/main'], 'exclude': []}
        assert merge['rules'] == [{'type': 'update'}]


    def test_the_app_cannot_merge_into_the_infrastructure_main(self):
        # A merged terraform change is applied with every production secret.
        value = json.loads((PATH.parent / 'inputs/infrastructure-helios.json').read_text())
        merge = module.render(value)['olympus-main-merge.json']
        assert all(actor['actor_type'] != 'Integration' for actor in merge['bypass_actors'])


    def test_invalid_inputs_rejected(self):
        for change in [
        {'app_id': None}, {'required_checks': []}, {'required_checks': [{'context': ''}]},
        {'required_checks': [{'context': 'build', 'integration_id': None}]},
        {'restrict_main_merge': 'yes'},
        {'non_olympus_bypass_actors': [{'actor_type': 'Integration', 'actor_id': 123, 'bypass_mode': 'always'}]},
        {'non_olympus_bypass_actors': [{'actor_type': 'DeployKey', 'actor_id': None, 'bypass_mode': 'pull_request'}]},
    ]:
            value = inputs()
            value.update(change)
            with self.assertRaises(ValueError):
                module.render(value)


if __name__ == "__main__":
    unittest.main()
