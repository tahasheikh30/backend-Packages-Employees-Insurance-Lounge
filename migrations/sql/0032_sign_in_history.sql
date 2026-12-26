-- Each account can list its own recent sign-ins (Settings, Security). Without this the audit log would be scanned.
CREATE INDEX audit_log_sign_in_idx ON audit_log (actor_id, id DESC) WHERE action = 'auth.login';
