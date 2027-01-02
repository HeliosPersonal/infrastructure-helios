#!/usr/bin/env python3
"""Render reviewable GitHub repository ruleset API inputs; never contacts GitHub."""
import argparse
import json
from pathlib import Path


def render(inputs):
    app = inputs['app_id']
    checks = inputs['required_checks']
    bypass = inputs['non_olympus_bypass_actors']
    if type(app) is not int or app <= 0:
        raise ValueError('app_id must be a positive integer')
    if not isinstance(checks, list) or not checks:
        raise ValueError('at least one required check is required')
    for check in checks:
        if not isinstance(check, dict) or set(check) - {'context', 'integration_id'} or not isinstance(check.get('context'), str) or not check['context'].strip():
            raise ValueError('each check needs a nonempty context and optional integration_id')
        if 'integration_id' in check and (type(check['integration_id']) is not int or check['integration_id'] <= 0):
            raise ValueError('integration_id must be a positive integer')
    if not isinstance(bypass, list):
        raise ValueError('non_olympus_bypass_actors must be a list')
    for actor in bypass:
        if not isinstance(actor, dict) or set(actor) != {'actor_type', 'actor_id', 'bypass_mode'} or actor['actor_type'] not in {'Integration', 'RepositoryRole', 'Team', 'User', 'OrganizationAdmin', 'DeployKey'} or actor['bypass_mode'] not in {'always', 'pull_request'}:
            raise ValueError('invalid bypass actor')
        if actor['actor_type'] == 'DeployKey':
            if actor['actor_id'] is not None or actor['bypass_mode'] != 'always':
                raise ValueError('DeployKey requires null ID and always mode')
        elif actor['actor_type'] == 'OrganizationAdmin':
            if actor['actor_id'] is not None:
                raise ValueError('OrganizationAdmin requires null ID')
        elif type(actor['actor_id']) is not int or actor['actor_id'] <= 0:
            raise ValueError('actor_id must be a positive integer')
        if actor['actor_type'] == 'Integration' and actor['actor_id'] == app:
            raise ValueError('App cannot bypass non-olympus scope')
    release = inputs.get('release_bypass_actors', [])
    deploy_key = {'actor_type': 'DeployKey', 'actor_id': None, 'bypass_mode': 'always'}
    if release not in ([], [deploy_key]):
        raise ValueError('release_bypass_actors may hold only the deploy key')
    restrict = inputs.get('restrict_main_merge', False)
    if type(restrict) is not bool:
        raise ValueError('restrict_main_merge must be true or false')
    def policy(name, include, exclude, actors, rules):
        return {'name': name, 'target': 'branch', 'enforcement': 'active',
                'bypass_actors': actors, 'conditions': {'ref_name': {'include': include, 'exclude': exclude}}, 'rules': rules}
    main = ['refs/heads/main']
    rulesets = {
        'olympus-app-branch-scope.json': policy('olympus-app-branch-scope', ['~ALL'], ['refs/heads/olympus/*', 'refs/heads/olympus/**/*', 'refs/heads/main'], bypass, [{'type': x} for x in ('creation', 'update', 'deletion')]),
        'olympus-main-pull-request.json': policy('olympus-main-pull-request', main, [], [{'actor_type': 'Integration', 'actor_id': app, 'bypass_mode': 'pull_request'}, *release], [{'type': 'pull_request', 'parameters': {'dismiss_stale_reviews_on_push': False, 'require_code_owner_review': False, 'require_last_push_approval': False, 'required_approving_review_count': 0, 'required_review_thread_resolution': False}}]),
        'olympus-main-checks.json': policy('olympus-main-checks', main, [], release, [{'type': 'required_status_checks', 'parameters': {'strict_required_status_checks_policy': True, 'required_status_checks': checks}}]),
        'olympus-main-history.json': policy('olympus-main-history', main, [], [], [{'type': x} for x in ('non_fast_forward', 'deletion')]),
    }
    if restrict:
        # No Integration in this list: a merge into main is then the owner's alone.
        admin = {'actor_type': 'OrganizationAdmin', 'actor_id': None, 'bypass_mode': 'always'}
        rulesets['olympus-main-merge.json'] = policy('olympus-main-merge', main, [], [admin, *release], [{'type': 'update'}])
    return rulesets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs', type=Path, help='owner-supplied JSON input')
    parser.add_argument('output', type=Path, help='new output directory')
    args = parser.parse_args()
    try:
        policies = render(json.loads(args.inputs.read_text()))
        args.output.mkdir(parents=True)
        for name, value in policies.items():
            path = args.output / name
            with path.open('x') as out:
                json.dump(value, out, indent=2)
                out.write('\n')
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.exit(1, f'error: {exc}\n')


if __name__ == '__main__':
    main()
