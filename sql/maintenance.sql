-- Run regularly using a maintenance role, not the web application credential.
DELETE FROM assistant.quota WHERE minute < now() - interval '1 day';
DELETE FROM assistant.answer_cache WHERE expires_at < now();
