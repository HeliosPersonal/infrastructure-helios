# Clients added to Keycloak. Secrets are not set here: Keycloak keeps the ones it has.

data "keycloak_openid_client" "overflow_realm_management" {
  realm_id  = "overflow"
  client_id = "realm-management"
}

data "keycloak_openid_client" "overflow_staging_realm_management" {
  realm_id  = "overflow-staging"
  client_id = "realm-management"
}

resource "keycloak_openid_client" "master_cloudflare_access" {
  lifecycle {
    prevent_destroy = true
  }

  access_type                                = "CONFIDENTIAL"
  always_display_in_console                  = false
  backchannel_logout_revoke_offline_sessions = false
  backchannel_logout_session_required        = true
  client_authenticator_type                  = "client-secret"
  client_id                                  = "cloudflare-access"
  consent_required                           = false
  direct_access_grants_enabled               = false
  display_on_consent_screen                  = false
  enabled                                    = true
  frontchannel_logout_enabled                = true
  full_scope_allowed                         = true
  implicit_flow_enabled                      = false
  import                                     = false
  name                                       = "Cloudflare Access (OpenObserve)"
  oauth2_device_authorization_grant_enabled  = false
  oauth2_jwt_authorization_grant_enabled     = false
  realm_id                                   = "master"
  require_dpop_bound_tokens                  = false
  service_accounts_enabled                   = false
  standard_flow_enabled                      = true
  standard_token_exchange_enabled            = false
  use_refresh_tokens                         = true
  use_refresh_tokens_client_credentials      = false
  valid_redirect_uris                        = ["https://underestimatedpriates.cloudflareaccess.com/cdn-cgi/access/callback"]
}

resource "keycloak_openid_client_default_scopes" "master_headlamp" {
  client_id      = keycloak_openid_client.master_headlamp.id
  default_scopes = ["email", "profile"]
  realm_id       = "master"
}

resource "keycloak_openid_client" "master_headlamp" {
  lifecycle {
    prevent_destroy = true
  }

  access_token_lifespan                      = "3600"
  access_type                                = "CONFIDENTIAL"
  admin_url                                  = "https://k8s.devoverflow.org"
  always_display_in_console                  = false
  backchannel_logout_revoke_offline_sessions = false
  backchannel_logout_session_required        = false
  base_url                                   = "/"
  client_authenticator_type                  = "client-secret"
  client_id                                  = "headlamp"
  consent_required                           = false
  description                                = "OIDC client for Headlamp Kubernetes Dashboard — update URLs below to match your base_domain"
  direct_access_grants_enabled               = true
  display_on_consent_screen                  = false
  enabled                                    = true
  frontchannel_logout_enabled                = false
  full_scope_allowed                         = true
  implicit_flow_enabled                      = false
  import                                     = false
  name                                       = "Headlamp K8s Dashboard"
  oauth2_device_authorization_grant_enabled  = false
  oauth2_jwt_authorization_grant_enabled     = false
  realm_id                                   = "master"
  require_dpop_bound_tokens                  = false
  root_url                                   = "https://k8s.devoverflow.org"
  service_accounts_enabled                   = false
  standard_flow_enabled                      = true
  standard_token_exchange_enabled            = false
  use_refresh_tokens                         = true
  use_refresh_tokens_client_credentials      = false
  valid_post_logout_redirect_uris            = ["https://k8s.devoverflow.org/*"]
  valid_redirect_uris                        = ["https://k8s.devoverflow.org/*", "https://k8s.devoverflow.org/oidc-callback"]
  web_origins                                = ["https://k8s.devoverflow.org"]
}

resource "keycloak_openid_audience_protocol_mapper" "master_headlamp_audience_headlamp" {
  add_to_access_token        = true
  add_to_id_token            = true
  add_to_token_introspection = true
  client_id                  = keycloak_openid_client.master_headlamp.id
  included_client_audience   = "headlamp"
  name                       = "audience-headlamp"
  realm_id                   = "master"
}

resource "keycloak_openid_user_attribute_protocol_mapper" "master_headlamp_email" {
  add_to_access_token        = true
  add_to_id_token            = true
  add_to_token_introspection = true
  add_to_userinfo            = true
  aggregate_attributes       = false
  claim_name                 = "email"
  claim_value_type           = "String"
  client_id                  = keycloak_openid_client.master_headlamp.id
  multivalued                = false
  name                       = "email"
  realm_id                   = "master"
  user_attribute             = "email"
}

resource "keycloak_openid_user_attribute_protocol_mapper" "master_headlamp_email_verified" {
  add_to_access_token        = true
  add_to_id_token            = true
  add_to_token_introspection = true
  add_to_userinfo            = true
  aggregate_attributes       = false
  claim_name                 = "email_verified"
  claim_value_type           = "boolean"
  client_id                  = keycloak_openid_client.master_headlamp.id
  multivalued                = false
  name                       = "email-verified"
  realm_id                   = "master"
  user_attribute             = "emailVerified"
}

resource "keycloak_openid_group_membership_protocol_mapper" "master_headlamp_groups" {
  add_to_access_token        = true
  add_to_id_token            = true
  add_to_token_introspection = true
  add_to_userinfo            = true
  claim_name                 = "groups"
  client_id                  = keycloak_openid_client.master_headlamp.id
  full_path                  = false
  name                       = "groups"
  realm_id                   = "master"
}

resource "keycloak_openid_user_attribute_protocol_mapper" "master_headlamp_preferred_username" {
  add_to_access_token        = true
  add_to_id_token            = true
  add_to_token_introspection = true
  add_to_userinfo            = true
  aggregate_attributes       = false
  claim_name                 = "preferred_username"
  claim_value_type           = "String"
  client_id                  = keycloak_openid_client.master_headlamp.id
  multivalued                = false
  name                       = "preferred_username"
  realm_id                   = "master"
  user_attribute             = "username"
}

resource "keycloak_openid_client" "olympus_olympus" {
  lifecycle {
    prevent_destroy = true
  }

  access_type                                = "CONFIDENTIAL"
  always_display_in_console                  = false
  backchannel_logout_revoke_offline_sessions = false
  backchannel_logout_session_required        = true
  client_authenticator_type                  = "client-secret"
  client_id                                  = "olympus"
  consent_required                           = false
  direct_access_grants_enabled               = false
  display_on_consent_screen                  = false
  enabled                                    = true
  frontchannel_logout_enabled                = true
  full_scope_allowed                         = true
  implicit_flow_enabled                      = false
  import                                     = false
  oauth2_device_authorization_grant_enabled  = false
  oauth2_jwt_authorization_grant_enabled     = false
  realm_id                                   = "olympus"
  require_dpop_bound_tokens                  = false
  service_accounts_enabled                   = false
  standard_flow_enabled                      = true
  standard_token_exchange_enabled            = false
  use_refresh_tokens                         = true
  use_refresh_tokens_client_credentials      = false
  valid_redirect_uris                        = ["https://olympus.devoverflow.org/api/v1/auth/callback"]
  web_origins                                = ["https://olympus.devoverflow.org"]
}

resource "keycloak_openid_client" "overflow_overflow" {
  lifecycle {
    prevent_destroy = true
  }

  access_type                                = "PUBLIC"
  always_display_in_console                  = false
  backchannel_logout_revoke_offline_sessions = false
  backchannel_logout_session_required        = false
  client_authenticator_type                  = "client-secret"
  client_id                                  = "overflow"
  consent_required                           = false
  description                                = "Resource server audience — not a real service. All tokens include this clientId in the 'aud' claim. Backend .NET services validate JWT audience against this value."
  direct_access_grants_enabled               = false
  display_on_consent_screen                  = false
  enabled                                    = true
  frontchannel_logout_enabled                = false
  full_scope_allowed                         = false
  implicit_flow_enabled                      = false
  import                                     = false
  name                                       = "Overflow Audience (Production)"
  oauth2_device_authorization_grant_enabled  = false
  oauth2_jwt_authorization_grant_enabled     = false
  realm_id                                   = "overflow"
  require_dpop_bound_tokens                  = false
  service_accounts_enabled                   = false
  standard_flow_enabled                      = false
  standard_token_exchange_enabled            = false
  use_refresh_tokens                         = true
  use_refresh_tokens_client_credentials      = false
  valid_post_logout_redirect_uris            = ["+"]
}

resource "keycloak_openid_client" "overflow_overflow_admin" {
  lifecycle {
    prevent_destroy = true
  }

  access_type                                = "CONFIDENTIAL"
  always_display_in_console                  = false
  backchannel_logout_revoke_offline_sessions = false
  backchannel_logout_session_required        = false
  client_authenticator_type                  = "client-secret"
  client_id                                  = "overflow-admin"
  consent_required                           = false
  description                                = "Service account client — used by the webapp signup route to create users via Keycloak Admin API"
  direct_access_grants_enabled               = false
  display_on_consent_screen                  = false
  enabled                                    = true
  frontchannel_logout_enabled                = false
  full_scope_allowed                         = true
  implicit_flow_enabled                      = false
  import                                     = false
  name                                       = "Overflow Admin (Production)"
  oauth2_device_authorization_grant_enabled  = false
  oauth2_jwt_authorization_grant_enabled     = false
  realm_id                                   = "overflow"
  require_dpop_bound_tokens                  = false
  service_accounts_enabled                   = true
  standard_flow_enabled                      = false
  standard_token_exchange_enabled            = false
  use_refresh_tokens                         = true
  use_refresh_tokens_client_credentials      = false
  valid_post_logout_redirect_uris            = ["+"]
}

resource "keycloak_openid_client_service_account_role" "overflow_overflow_admin_manage_users" {
  client_id               = data.keycloak_openid_client.overflow_realm_management.id
  realm_id                = "overflow"
  role                    = "manage-users"
  service_account_user_id = keycloak_openid_client.overflow_overflow_admin.service_account_user_id
}

resource "keycloak_openid_client_service_account_role" "overflow_overflow_admin_view_users" {
  client_id               = data.keycloak_openid_client.overflow_realm_management.id
  realm_id                = "overflow"
  role                    = "view-users"
  service_account_user_id = keycloak_openid_client.overflow_overflow_admin.service_account_user_id
}

resource "keycloak_openid_client" "overflow_overflow_postman" {
  lifecycle {
    prevent_destroy = true
  }

  access_type                                = "PUBLIC"
  always_display_in_console                  = false
  backchannel_logout_revoke_offline_sessions = false
  backchannel_logout_session_required        = false
  client_authenticator_type                  = "client-secret"
  client_id                                  = "overflow-postman"
  consent_required                           = false
  description                                = "Public OIDC client for API testing with Postman — uses password grant to obtain tokens"
  direct_access_grants_enabled               = true
  display_on_consent_screen                  = false
  enabled                                    = true
  frontchannel_logout_enabled                = false
  full_scope_allowed                         = true
  implicit_flow_enabled                      = false
  import                                     = false
  name                                       = "Overflow Postman (Production)"
  oauth2_device_authorization_grant_enabled  = false
  oauth2_jwt_authorization_grant_enabled     = false
  realm_id                                   = "overflow"
  require_dpop_bound_tokens                  = false
  service_accounts_enabled                   = false
  standard_flow_enabled                      = true
  standard_token_exchange_enabled            = false
  use_refresh_tokens                         = true
  use_refresh_tokens_client_credentials      = false
  valid_post_logout_redirect_uris            = ["+"]
  valid_redirect_uris                        = ["https://oauth.pstmn.io/v1/callback"]
  web_origins                                = ["https://oauth.pstmn.io"]
}

resource "keycloak_openid_audience_protocol_mapper" "overflow_overflow_postman_overflow_audience" {
  add_to_access_token        = true
  add_to_id_token            = false
  add_to_token_introspection = true
  client_id                  = keycloak_openid_client.overflow_overflow_postman.id
  included_client_audience   = "overflow"
  name                       = "overflow-audience"
  realm_id                   = "overflow"
}

resource "keycloak_openid_client" "overflow_overflow_web" {
  lifecycle {
    prevent_destroy = true
  }

  access_type                                = "CONFIDENTIAL"
  always_display_in_console                  = false
  backchannel_logout_revoke_offline_sessions = false
  backchannel_logout_session_required        = false
  client_authenticator_type                  = "client-secret"
  client_id                                  = "overflow-web"
  consent_required                           = false
  description                                = "Confidential OIDC client for the Next.js frontend — used by devoverflow.org"
  direct_access_grants_enabled               = true
  display_on_consent_screen                  = false
  enabled                                    = true
  frontchannel_logout_enabled                = false
  full_scope_allowed                         = true
  implicit_flow_enabled                      = false
  import                                     = false
  name                                       = "Overflow Web App (Production)"
  oauth2_device_authorization_grant_enabled  = false
  oauth2_jwt_authorization_grant_enabled     = false
  realm_id                                   = "overflow"
  require_dpop_bound_tokens                  = false
  service_accounts_enabled                   = false
  standard_flow_enabled                      = true
  standard_token_exchange_enabled            = false
  use_refresh_tokens                         = true
  use_refresh_tokens_client_credentials      = false
  valid_post_logout_redirect_uris            = ["+"]
  valid_redirect_uris                        = ["https://devoverflow.org/*", "https://www.devoverflow.org/*"]
  web_origins                                = ["https://devoverflow.org", "https://www.devoverflow.org"]
}

resource "keycloak_openid_audience_protocol_mapper" "overflow_overflow_web_overflow_audience" {
  add_to_access_token        = true
  add_to_id_token            = false
  add_to_token_introspection = true
  client_id                  = keycloak_openid_client.overflow_overflow_web.id
  included_client_audience   = "overflow"
  name                       = "overflow-audience"
  realm_id                   = "overflow"
}

resource "keycloak_openid_client" "overflow_staging_overflow_admin" {
  lifecycle {
    prevent_destroy = true
  }

  access_type                                = "CONFIDENTIAL"
  always_display_in_console                  = false
  backchannel_logout_revoke_offline_sessions = false
  backchannel_logout_session_required        = false
  client_authenticator_type                  = "client-secret"
  client_id                                  = "overflow-admin"
  consent_required                           = false
  description                                = "Service account client — used by the webapp signup route and DataSeederService to create/manage users via Keycloak Admin API"
  direct_access_grants_enabled               = false
  display_on_consent_screen                  = false
  enabled                                    = true
  frontchannel_logout_enabled                = false
  full_scope_allowed                         = true
  implicit_flow_enabled                      = false
  import                                     = false
  name                                       = "Overflow Admin (Staging)"
  oauth2_device_authorization_grant_enabled  = false
  oauth2_jwt_authorization_grant_enabled     = false
  realm_id                                   = "overflow-staging"
  require_dpop_bound_tokens                  = false
  service_accounts_enabled                   = true
  standard_flow_enabled                      = false
  standard_token_exchange_enabled            = false
  use_refresh_tokens                         = true
  use_refresh_tokens_client_credentials      = false
  valid_post_logout_redirect_uris            = ["+"]
}

resource "keycloak_openid_client_service_account_role" "overflow_staging_overflow_admin_manage_users" {
  client_id               = data.keycloak_openid_client.overflow_staging_realm_management.id
  realm_id                = "overflow-staging"
  role                    = "manage-users"
  service_account_user_id = keycloak_openid_client.overflow_staging_overflow_admin.service_account_user_id
}

resource "keycloak_openid_client_service_account_role" "overflow_staging_overflow_admin_view_users" {
  client_id               = data.keycloak_openid_client.overflow_staging_realm_management.id
  realm_id                = "overflow-staging"
  role                    = "view-users"
  service_account_user_id = keycloak_openid_client.overflow_staging_overflow_admin.service_account_user_id
}

resource "keycloak_openid_client" "overflow_staging_overflow_postman" {
  lifecycle {
    prevent_destroy = true
  }

  access_type                                = "PUBLIC"
  always_display_in_console                  = false
  backchannel_logout_revoke_offline_sessions = false
  backchannel_logout_session_required        = false
  client_authenticator_type                  = "client-secret"
  client_id                                  = "overflow-postman"
  consent_required                           = false
  description                                = "Public OIDC client for API testing with Postman — uses password grant to obtain tokens"
  direct_access_grants_enabled               = true
  display_on_consent_screen                  = false
  enabled                                    = true
  frontchannel_logout_enabled                = false
  full_scope_allowed                         = true
  implicit_flow_enabled                      = false
  import                                     = false
  name                                       = "Overflow Postman (Staging)"
  oauth2_device_authorization_grant_enabled  = false
  oauth2_jwt_authorization_grant_enabled     = false
  realm_id                                   = "overflow-staging"
  require_dpop_bound_tokens                  = false
  service_accounts_enabled                   = false
  standard_flow_enabled                      = true
  standard_token_exchange_enabled            = false
  use_refresh_tokens                         = true
  use_refresh_tokens_client_credentials      = false
  valid_post_logout_redirect_uris            = ["+"]
  valid_redirect_uris                        = ["https://oauth.pstmn.io/v1/callback"]
  web_origins                                = ["https://oauth.pstmn.io"]
}

resource "keycloak_openid_audience_protocol_mapper" "overflow_staging_overflow_postman_overflow_staging_audience" {
  add_to_access_token        = true
  add_to_id_token            = false
  add_to_token_introspection = true
  client_id                  = keycloak_openid_client.overflow_staging_overflow_postman.id
  included_client_audience   = "overflow-staging"
  name                       = "overflow-staging-audience"
  realm_id                   = "overflow-staging"
}

resource "keycloak_openid_client" "overflow_staging_overflow_staging" {
  lifecycle {
    prevent_destroy = true
  }

  access_type                                = "PUBLIC"
  always_display_in_console                  = false
  backchannel_logout_revoke_offline_sessions = false
  backchannel_logout_session_required        = false
  client_authenticator_type                  = "client-secret"
  client_id                                  = "overflow-staging"
  consent_required                           = false
  description                                = "Resource server audience — not a real service. All tokens include this clientId in the 'aud' claim. Backend .NET services validate JWT audience against this value."
  direct_access_grants_enabled               = false
  display_on_consent_screen                  = false
  enabled                                    = true
  frontchannel_logout_enabled                = false
  full_scope_allowed                         = false
  implicit_flow_enabled                      = false
  import                                     = false
  name                                       = "Overflow Audience (Staging)"
  oauth2_device_authorization_grant_enabled  = false
  oauth2_jwt_authorization_grant_enabled     = false
  realm_id                                   = "overflow-staging"
  require_dpop_bound_tokens                  = false
  service_accounts_enabled                   = false
  standard_flow_enabled                      = false
  standard_token_exchange_enabled            = false
  use_refresh_tokens                         = true
  use_refresh_tokens_client_credentials      = false
  valid_post_logout_redirect_uris            = ["+"]
}

resource "keycloak_openid_client" "overflow_staging_overflow_web" {
  lifecycle {
    prevent_destroy = true
  }

  access_type                                = "CONFIDENTIAL"
  always_display_in_console                  = false
  backchannel_logout_revoke_offline_sessions = false
  backchannel_logout_session_required        = false
  client_authenticator_type                  = "client-secret"
  client_id                                  = "overflow-web"
  consent_required                           = false
  description                                = "Confidential OIDC client for the Next.js frontend — used by staging.devoverflow.org"
  direct_access_grants_enabled               = true
  display_on_consent_screen                  = false
  enabled                                    = true
  frontchannel_logout_enabled                = false
  full_scope_allowed                         = true
  implicit_flow_enabled                      = false
  import                                     = false
  name                                       = "Overflow Web App (Staging)"
  oauth2_device_authorization_grant_enabled  = false
  oauth2_jwt_authorization_grant_enabled     = false
  realm_id                                   = "overflow-staging"
  require_dpop_bound_tokens                  = false
  service_accounts_enabled                   = false
  standard_flow_enabled                      = true
  standard_token_exchange_enabled            = false
  use_refresh_tokens                         = true
  use_refresh_tokens_client_credentials      = false
  valid_post_logout_redirect_uris            = ["+"]
  valid_redirect_uris                        = ["https://staging.devoverflow.org/*"]
  web_origins                                = ["https://staging.devoverflow.org"]
}

resource "keycloak_openid_client" "overflow_staging_overflow_web_local" {
  lifecycle {
    prevent_destroy = true
  }

  access_type                                = "CONFIDENTIAL"
  always_display_in_console                  = false
  backchannel_logout_revoke_offline_sessions = false
  backchannel_logout_session_required        = false
  client_authenticator_type                  = "client-secret"
  client_id                                  = "overflow-web-local"
  consent_required                           = false
  description                                = "Confidential OIDC client — used when running webapp locally against staging Keycloak"
  direct_access_grants_enabled               = true
  display_on_consent_screen                  = false
  enabled                                    = true
  frontchannel_logout_enabled                = false
  full_scope_allowed                         = true
  implicit_flow_enabled                      = false
  import                                     = false
  name                                       = "Overflow Web App (Local Development)"
  oauth2_device_authorization_grant_enabled  = false
  oauth2_jwt_authorization_grant_enabled     = false
  realm_id                                   = "overflow-staging"
  require_dpop_bound_tokens                  = false
  service_accounts_enabled                   = false
  standard_flow_enabled                      = true
  standard_token_exchange_enabled            = false
  use_refresh_tokens                         = true
  use_refresh_tokens_client_credentials      = false
  valid_post_logout_redirect_uris            = ["+"]
  valid_redirect_uris                        = ["http://localhost:3000/*", "http://localhost:4000/*"]
  web_origins                                = ["http://localhost:3000", "http://localhost:4000"]
}

resource "keycloak_openid_audience_protocol_mapper" "overflow_staging_overflow_web_local_overflow_staging_audience" {
  add_to_access_token        = true
  add_to_id_token            = false
  add_to_token_introspection = true
  client_id                  = keycloak_openid_client.overflow_staging_overflow_web_local.id
  included_client_audience   = "overflow-staging"
  name                       = "overflow-staging-audience"
  realm_id                   = "overflow-staging"
}

resource "keycloak_openid_audience_protocol_mapper" "overflow_staging_overflow_web_overflow_staging_audience" {
  add_to_access_token        = true
  add_to_id_token            = false
  add_to_token_introspection = true
  client_id                  = keycloak_openid_client.overflow_staging_overflow_web.id
  included_client_audience   = "overflow-staging"
  name                       = "overflow-staging-audience"
  realm_id                   = "overflow-staging"
}
