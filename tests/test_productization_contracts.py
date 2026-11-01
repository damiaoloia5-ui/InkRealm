import unittest
from pydantic import ValidationError
from cloud.contracts import Announcement, CommunityEntry, ReleaseDescriptor, ConsentChange, UsageEvent, DiagnosticEvent


NOW = '2026-11-01T00:00:00Z'
LATER = '2026-11-08T00:00:00Z'


class ProductContractsTests(unittest.TestCase):
    def usage(self):
        return dict(event_id='a'*32, operation_id='b'*32, schema_version='1', purpose='usage', consent_version=1,
                    feature_id='book_title', app_version='0.2.0', rule_version='1.0.0', outcome='completed',
                    duration_bucket='5_to_30s', occurred_at=NOW)

    def test_minimal_usage_and_diagnostic_are_valid(self):
        UsageEvent.model_validate(self.usage())
        DiagnosticEvent.model_validate(dict(event_id='c'*32, schema_version='1', purpose='diagnostics',
            consent_version=1, feature_id='prose', app_version='0.2.0', error_code='storage_failed',
            os_family='windows_11', occurred_at=NOW))

    def test_extra_identity_and_secret_fields_are_rejected(self):
        for field in ('account_id', 'book_title', 'content', 'prompt', 'api_key', 'path', 'details', 'model_name'):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                UsageEvent.model_validate({**self.usage(), field: 'secret'})

    def test_text_cannot_be_smuggled_into_enumerations(self):
        for field in ('feature_id', 'outcome', 'duration_bucket', 'app_version', 'operation_id', 'purpose'):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                UsageEvent.model_validate({**self.usage(), field: '小说正文 / 私人路径'})

    def test_missing_consent_or_naive_time_is_rejected(self):
        for value in (0, -1, True, '1'):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                UsageEvent.model_validate({**self.usage(), 'consent_version': value})
        with self.assertRaises(ValidationError):
            UsageEvent.model_validate({**self.usage(), 'occurred_at': '2026-11-01T00:00:00'})

    def test_consent_cannot_authorize_training_or_coerce_strings(self):
        ConsentChange(purpose='usage', consent_version=1, enabled=False, expected_revision=0)
        for change in ({'purpose': 'training'}, {'enabled': 'false'}, {'account_id': 'other'}):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                ConsentChange.model_validate(dict(purpose='usage', consent_version=1, enabled=False,
                                                  expected_revision=0) | change)

    def test_inactive_community_never_contains_a_qr(self):
        base = dict(id='writers', revision=1, state='refreshing', name='作者交流群')
        CommunityEntry.model_validate(base)
        with self.assertRaises(ValidationError):
            CommunityEntry.model_validate(base | {'image_asset': 'old_qr'})
        with self.assertRaises(ValidationError):
            CommunityEntry.model_validate(base | {'state': 'available'})
        active = base | dict(state='available', image_asset='qr_v2', verified_at=NOW, expires_at=LATER)
        CommunityEntry.model_validate(active)
        for change in ({'image_asset': 'https://untrusted.invalid/qr'}, {'expires_at': NOW}):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                CommunityEntry.model_validate(active | change)

    def test_release_announcement_must_bind_to_a_release(self):
        base = dict(id='notice', revision=1, kind='release', title='新版说明', summary='示例', body_text='示例正文',
                    published_at=NOW, expires_at=LATER)
        with self.assertRaises(ValidationError):
            Announcement.model_validate(base)
        Announcement.model_validate(base | {'release_id': 'release_021'})
        with self.assertRaises(ValidationError):
            Announcement.model_validate(base | {'release_id': 'release_021', 'expires_at': NOW})

    def test_release_package_type_and_schema_bounds_are_explicit(self):
        base = dict(release_id='release_021', version='0.2.1', channel='stable', platform='windows-x86_64',
                    package_kind='portable', artifact_id='artifact_021', size_bytes=100, sha256='a'*64,
                    signature='x'*88, signing_key_id='test_only', min_updater_version='0.1.0', engine_protocol=1,
                    data_schema_min=1, data_schema_max=1, published_at=NOW, expires_at=LATER)
        ReleaseDescriptor.model_validate(base)
        for change in ({'data_schema_min': 2}, {'package_kind': 'arbitrary_zip'}, {'size_bytes': True},
                       {'command': 'arbitrary command'}, {'expires_at': NOW}):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                ReleaseDescriptor.model_validate(base | change)
