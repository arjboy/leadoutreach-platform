-- Adds the ai_byok feature + ai_generations_per_day limit to the default plan templates
-- (docs/ENTITLEMENTS.md). Existing custom plans/licenses are untouched: missing keys already
-- default to ai_byok=true / ai_generations_per_day=null (unlimited) when read (section 3).
UPDATE plans SET entitlements_json =
 '{"v":1,"limits":{"leads_per_day":25,"leads_per_month":75,"searches_per_day":5,"messages_per_day":25,"whatsapp_accounts":1,"email_accounts":1,"projects":1,"ai_generations_per_day":0},"features":{"schedules":false,"rotation":false,"enrichment":true,"import":true,"export":false,"google_signin":true,"live_announcements":true,"campaigns":false,"ai_byok":false},"policy":{"min_app_version":null,"offline_grace_days":null,"expiry_grace_days":0}}'
 WHERE id = 'plan_trial';
UPDATE plans SET entitlements_json =
 '{"v":1,"limits":{"leads_per_day":100,"leads_per_month":2000,"searches_per_day":20,"messages_per_day":100,"whatsapp_accounts":1,"email_accounts":1,"projects":3,"ai_generations_per_day":20},"features":{"schedules":true,"rotation":false,"enrichment":true,"import":true,"export":true,"google_signin":true,"live_announcements":true,"campaigns":true,"ai_byok":true},"policy":{"min_app_version":null,"offline_grace_days":null,"expiry_grace_days":0}}'
 WHERE id = 'plan_starter';
UPDATE plans SET entitlements_json =
 '{"v":1,"limits":{"leads_per_day":500,"leads_per_month":10000,"searches_per_day":100,"messages_per_day":500,"whatsapp_accounts":3,"email_accounts":3,"projects":20,"ai_generations_per_day":200},"features":{"schedules":true,"rotation":true,"enrichment":true,"import":true,"export":true,"google_signin":true,"live_announcements":true,"campaigns":true,"ai_byok":true},"policy":{"min_app_version":null,"offline_grace_days":null,"expiry_grace_days":0}}'
 WHERE id = 'plan_pro';
UPDATE plans SET entitlements_json =
 '{"v":1,"limits":{"leads_per_day":null,"leads_per_month":null,"searches_per_day":null,"messages_per_day":null,"whatsapp_accounts":null,"email_accounts":null,"projects":null,"ai_generations_per_day":null},"features":{"schedules":true,"rotation":true,"enrichment":true,"import":true,"export":true,"google_signin":true,"live_announcements":true,"campaigns":true,"ai_byok":true},"policy":{"min_app_version":null,"offline_grace_days":null,"expiry_grace_days":0}}'
 WHERE id = 'plan_unlimited';
