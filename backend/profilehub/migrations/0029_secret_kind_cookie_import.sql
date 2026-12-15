-- Cookie import was broken: 0022 and 0023 rebuilt secret_kind_check without 'cookie_import'
-- (added by 0015), so importing cookies failed with a 500. One list with every kind in use.
ALTER TABLE secret DROP CONSTRAINT IF EXISTS secret_kind_check;
ALTER TABLE secret ADD CONSTRAINT secret_kind_check CHECK (kind IN (
    'proxy_password', 'account_password', 'account_totp_seed',
    'account_recovery', 'operator_totp_seed', 'runtime_control_token',
    'telegram_api_hash', 'telegram_session', 'cookie_import'
));
