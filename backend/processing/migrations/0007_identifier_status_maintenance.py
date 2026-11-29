"""Склейка систем мониторинга, статусы CI, мигание, ремонт и карантин.

Миграция дополняет конвейер из 0005/0006:

* `processing_resolve_ci` ищет ресурс по `api_ciidentifier` (система + тип +
  значение), а при первом совпадении по имени закрепляет идентификатор.
  Нераспознанное событие попадает в `api_unmatchedevent`.
* `processing_derive_ci_status` собирает статус CI из `api_cicheck` и правил
  `api_cistatusrule`; `processing_apply_ci_status` обновляет CI и сервисы.
* Триггер на `api_event` пишет переходы в `api_eventtransition` (hypertable)
  и обновляет `api_cistability`; при мигании в историю инцидента пишется одно
  предупреждение вместо рассылки по каждому событию.
* Окно `api_maintenancewindow` подавляет событие: оно сохраняется со статусом
  `suppressed`, но не открывает инцидент и не меняет состояние ресурса.
* План `api_onboardingplan` пропускает discovery/import только в свое окно;
  остальные ресурсы создаются в статусе `pending` (карантин).
* `api_cicheckhistory` и `api_eventtransition` становятся hypertable
  TimescaleDB, если расширение доступно.
"""
from django.db import migrations, models

GROUPING_LOCK_ID = 7_310_001

FORWARD_SQL = r"""
-- 1. Новые поля конвейера: идентификатор, качество разбора, недостающие поля.
ALTER TABLE processing_incomingevent
    ADD COLUMN IF NOT EXISTS identifier_type varchar(20) NOT NULL DEFAULT 'hostname',
    ADD COLUMN IF NOT EXISTS identifier_value varchar(300) NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS parse_status varchar(10) NOT NULL DEFAULT 'ok',
    ADD COLUMN IF NOT EXISTS parse_missing jsonb NOT NULL DEFAULT '[]'::jsonb;

ALTER TABLE processing_eventstream
    ADD COLUMN IF NOT EXISTS identifier_type varchar(20) NOT NULL DEFAULT 'hostname',
    ADD COLUMN IF NOT EXISTS identifier_value varchar(300) NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS parse_status varchar(10) NOT NULL DEFAULT 'ok',
    ADD COLUMN IF NOT EXISTS parse_missing jsonb NOT NULL DEFAULT '[]'::jsonb;

ALTER TABLE processing_eventcache
    ADD COLUMN IF NOT EXISTS identifier_type varchar(20) NOT NULL DEFAULT 'hostname',
    ADD COLUMN IF NOT EXISTS identifier_value varchar(300) NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS parse_status varchar(10) NOT NULL DEFAULT 'ok',
    ADD COLUMN IF NOT EXISTS parse_missing jsonb NOT NULL DEFAULT '[]'::jsonb;

ALTER TABLE processing_eventarchive
    ADD COLUMN IF NOT EXISTS identifier_type varchar(20) NOT NULL DEFAULT 'hostname',
    ADD COLUMN IF NOT EXISTS identifier_value varchar(300) NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS parse_status varchar(10) NOT NULL DEFAULT 'ok',
    ADD COLUMN IF NOT EXISTS parse_missing jsonb NOT NULL DEFAULT '[]'::jsonb;

-- Django-операции AddField ниже добавляют те же колонки в processing_incomingevent
-- и снимают временный DEFAULT. Вебхук вставляет строку сырым SQL без новых
-- колонок, поэтому DEFAULT нужен и после миграции.
ALTER TABLE processing_incomingevent
    ALTER COLUMN identifier_type SET DEFAULT 'hostname',
    ALTER COLUMN identifier_value SET DEFAULT '',
    ALTER COLUMN parse_status SET DEFAULT 'ok',
    ALTER COLUMN parse_missing SET DEFAULT '[]'::jsonb;

-- Старые функции (0005) вставляют события без новых полей. Им нужны
-- значения по умолчанию на уровне базы, иначе NOT NULL не даст записать.
ALTER TABLE api_event ALTER COLUMN parse_status SET DEFAULT 'ok';
ALTER TABLE api_event ALTER COLUMN parse_missing SET DEFAULT '[]'::jsonb;
ALTER TABLE api_event ALTER COLUMN is_flapping SET DEFAULT false;
ALTER TABLE api_event ALTER COLUMN suppressed_reason SET DEFAULT '';
ALTER TABLE api_configurationitem ALTER COLUMN current_status SET DEFAULT 'unknown';
ALTER TABLE api_configurationitem ALTER COLUMN missed_discovery_runs SET DEFAULT 0;

-- 2. Поиск CI по идентификатору системы мониторинга.
CREATE OR REPLACE FUNCTION processing_resolve_ci(
    p_source text,
    p_id_type text,
    p_value text,
    p_name text
) RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
    sys_id bigint;
    ci_id bigint;
    v_type text := nullif(btrim(coalesce(p_id_type, '')), '');
    v_value text := nullif(btrim(coalesce(p_value, '')), '');
    v_name text := nullif(btrim(coalesce(p_name, '')), '');
BEGIN
    sys_id := processing_monitoring_system(p_source);

    IF v_value IS NOT NULL THEN
        SELECT i.ci_id INTO ci_id
        FROM api_ciidentifier i
        WHERE i.monitoring_system_id = sys_id
          AND i.id_type = coalesce(v_type, 'hostname')
          AND i.value = v_value
        LIMIT 1;
        IF ci_id IS NOT NULL THEN
            RETURN ci_id;
        END IF;
    END IF;

    -- Старые события и ручной каталог: имя ресурса как запасной вариант.
    IF v_name IS NOT NULL THEN
        SELECT c.id INTO ci_id
        FROM api_configurationitem c
        WHERE c.name = v_name
        ORDER BY c.id
        LIMIT 1;
        IF ci_id IS NOT NULL THEN
            IF v_value IS NOT NULL THEN
                INSERT INTO api_ciidentifier
                    (ci_id, monitoring_system_id, id_type, value, created_at)
                VALUES
                    (ci_id, sys_id, coalesce(v_type, 'hostname'), v_value, clock_timestamp())
                ON CONFLICT (monitoring_system_id, id_type, value) DO NOTHING;
            END IF;
            RETURN ci_id;
        END IF;
    END IF;

    RETURN NULL;
END
$$;

-- 3. Статус CI из проверок и правил.
CREATE OR REPLACE FUNCTION processing_derive_ci_status(
    p_ci bigint,
    p_fallback text DEFAULT NULL
) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE
    checks jsonb;
    rule record;
    cond jsonb;
    matches boolean;
    fallback text := coalesce(nullif(p_fallback, ''), 'unknown');
    v_class bigint;
BEGIN
    SELECT ci_class_id INTO v_class FROM api_configurationitem WHERE id = p_ci;
    SELECT coalesce(jsonb_object_agg(check_type, state), '{}'::jsonb)
    INTO checks
    FROM api_cicheck
    WHERE ci_id = p_ci;

    IF checks = '{}'::jsonb THEN
        RETURN fallback;
    END IF;

    FOR rule IN
        SELECT r.*
        FROM api_cistatusrule r
        WHERE r.is_active
          AND (r.ci_class_id IS NULL OR r.ci_class_id = v_class)
        ORDER BY r.priority DESC, r.id
    LOOP
        matches := true;
        FOR cond IN SELECT * FROM jsonb_array_elements(coalesce(rule.conditions, '[]'::jsonb))
        LOOP
            IF checks ->> (cond ->> 'check_type') IS DISTINCT FROM (cond ->> 'state') THEN
                matches := false;
                EXIT;
            END IF;
        END LOOP;
        IF matches AND jsonb_array_length(coalesce(rule.conditions, '[]'::jsonb)) > 0 THEN
            RETURN rule.result_status;
        END IF;
    END LOOP;

    IF EXISTS (SELECT 1 FROM jsonb_each_text(checks) AS c(k, v) WHERE c.v = 'down') THEN
        RETURN 'down';
    END IF;
    IF EXISTS (SELECT 1 FROM jsonb_each_text(checks) AS c(k, v) WHERE c.v = 'degraded') THEN
        RETURN 'degraded';
    END IF;
    IF EXISTS (SELECT 1 FROM jsonb_each_text(checks) AS c(k, v) WHERE c.v = 'ok') THEN
        RETURN 'ok';
    END IF;
    RETURN 'unknown';
END
$$;

CREATE OR REPLACE FUNCTION processing_apply_ci_status(p_ci bigint, p_status text)
RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    v_status text := coalesce(nullif(p_status, ''), 'unknown');
BEGIN
    UPDATE api_configurationitem
    SET current_status = v_status,
        status_updated_at = clock_timestamp()
    WHERE id = p_ci
      AND current_status IS DISTINCT FROM v_status;

    PERFORM processing_update_service_statuses(
        ARRAY(SELECT sc.service_id FROM api_serviceci sc WHERE sc.ci_id = p_ci)
    );
END
$$;

-- 4. Ремонтное окно для ресурса в момент времени.
CREATE OR REPLACE FUNCTION processing_maintenance_window(p_ci bigint, p_at timestamptz)
RETURNS bigint
LANGUAGE sql STABLE AS $$
    SELECT w.id
    FROM api_maintenancewindow w
    JOIN api_configurationitem c ON c.id = p_ci
    WHERE w.is_active
      AND w.starts_at <= p_at
      AND w.ends_at > p_at
      AND EXISTS (
          SELECT 1
          FROM api_maintenancewindowscope s
          WHERE s.window_id = w.id
            AND (
                s.ci_id = p_ci
                OR s.service_id IN (
                    SELECT sc.service_id FROM api_serviceci sc WHERE sc.ci_id = p_ci
                )
                OR s.zone_id = c.zone_id
                OR s.ci_class_id = c.ci_class_id
            )
      )
    ORDER BY w.starts_at DESC, w.id DESC
    LIMIT 1
$$;

-- 5. План внедрения: разрешено ли создавать этот CI сейчас.
CREATE OR REPLACE FUNCTION processing_onboarding_plan(
    p_name text,
    p_ip inet,
    p_class bigint,
    p_at timestamptz DEFAULT clock_timestamp()
) RETURNS bigint
LANGUAGE sql STABLE AS $$
    SELECT i.plan_id
    FROM api_onboardingplanitem i
    JOIN api_onboardingplan p ON p.id = i.plan_id
    WHERE p.status IN ('approved', 'active')
      AND p.window_start <= p_at
      AND p.window_end >= p_at
      AND (
          (p_name IS NOT NULL AND i.expected_name = p_name)
          OR (p_ip IS NOT NULL AND i.expected_ip = p_ip)
      )
      AND (i.ci_class_id IS NULL OR i.ci_class_id = p_class)
    ORDER BY p.window_start DESC, i.id
    LIMIT 1
$$;

-- 6. Качество разбора и признак мигания у только что созданного события.
CREATE OR REPLACE FUNCTION processing_update_event_parse(
    ev processing_incomingevent,
    p_ci bigint
) RETURNS void
LANGUAGE sql AS $$
    UPDATE api_event e
    SET parse_status = coalesce(nullif(ev.parse_status, ''), 'ok'),
        parse_missing = coalesce(ev.parse_missing, '[]'::jsonb),
        is_flapping = coalesce(
            (SELECT s.is_flapping FROM api_cistability s
             WHERE s.ci_id = p_ci AND s.window_minutes = 60 LIMIT 1),
            false
        )
    WHERE e.ci_id = p_ci
      AND e.event_time = ev.received_at
      AND e.monitoring_system_id = (
          SELECT ms.id FROM api_monitoringsystem ms
          WHERE ms.system_type = ev.source
          ORDER BY ms.id LIMIT 1
      )
      AND e.status IN ('firing', 'resolved')
$$;

-- 7. Честные секунды ремонта и доступность сервиса.
CREATE OR REPLACE FUNCTION processing_maintenance_seconds(
    p_service bigint,
    p_from timestamptz,
    p_to timestamptz
) RETURNS integer
LANGUAGE sql STABLE AS $$
    SELECT coalesce(
        sum(
            greatest(0, extract(epoch from (
                least(w.ends_at, p_to) - greatest(w.starts_at, p_from)
            )))
        ),
        0
    )::integer
    FROM api_maintenancewindow w
    WHERE w.is_active
      AND w.starts_at < p_to
      AND w.ends_at > p_from
      AND EXISTS (
          SELECT 1
          FROM api_maintenancewindowscope s
          WHERE s.window_id = w.id
            AND (
                s.service_id = p_service
                OR s.ci_id IN (SELECT sc.ci_id FROM api_serviceci sc WHERE sc.service_id = p_service)
                OR s.zone_id IN (
                    SELECT ci.zone_id FROM api_serviceci sc
                    JOIN api_configurationitem ci ON ci.id = sc.ci_id
                    WHERE sc.service_id = p_service
                )
                OR s.ci_class_id IN (
                    SELECT ci.ci_class_id FROM api_serviceci sc
                    JOIN api_configurationitem ci ON ci.id = sc.ci_id
                    WHERE sc.service_id = p_service
                )
            )
      )
$$;

CREATE OR REPLACE FUNCTION processing_refresh_service_availability(
    p_service bigint,
    p_from timestamptz,
    p_to timestamptz
) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    total_seconds integer;
    maintenance integer;
    downtime integer;
BEGIN
    total_seconds := greatest(0, extract(epoch from (p_to - p_from))::integer);
    maintenance := processing_maintenance_seconds(p_service, p_from, p_to);

    SELECT coalesce(sum(
        greatest(0, extract(epoch from (
            least(coalesce(i.resolved_at, p_to), p_to)
            - greatest(i.started_at, p_from)
        )))
    ), 0)::integer
    INTO downtime
    FROM api_incidentservice isv
    JOIN api_incident i ON i.id = isv.incident_id
    WHERE isv.service_id = p_service
      AND i.started_at < p_to
      AND coalesce(i.resolved_at, p_to) > p_from;

    downtime := greatest(0, downtime - maintenance);

    INSERT INTO api_serviceavailability
        (service_id, period_start, period_end, uptime_seconds, downtime_seconds,
         maintenance_seconds, updated_at)
    VALUES
        (p_service, p_from, p_to,
         greatest(0, total_seconds - downtime - maintenance),
         downtime, maintenance, clock_timestamp())
    ON CONFLICT (service_id, period_start, period_end) DO UPDATE
    SET uptime_seconds = EXCLUDED.uptime_seconds,
        downtime_seconds = EXCLUDED.downtime_seconds,
        maintenance_seconds = EXCLUDED.maintenance_seconds,
        updated_at = clock_timestamp();
END
$$;

-- 8. Статус сервиса теперь учитывает собственный статус CI, а не только
-- ResourceState. Для старых данных ResourceState остается запасным вариантом.
CREATE OR REPLACE FUNCTION processing_update_service_statuses(p_service_ids bigint[])
RETURNS void
LANGUAGE sql AS $$
    UPDATE api_businessservice b
    SET current_status = x.status,
        status_updated_at = clock_timestamp()
    FROM (
        SELECT bs.id,
               CASE
                   WHEN bool_or(coalesce(c.current_status, 'unknown') = 'down') THEN 'down'
                   WHEN bool_or(coalesce(c.current_status, 'unknown') = 'degraded') THEN 'degraded'
                   WHEN bool_or(st.is_failing AND st.severity = 'critical') THEN 'down'
                   WHEN bool_or(st.is_failing) THEN 'degraded'
                   WHEN bool_or(c.id IS NOT NULL) THEN 'ok'
                   ELSE 'unknown'
               END AS status
        FROM api_businessservice bs
        LEFT JOIN api_serviceci sc ON sc.service_id = bs.id
        LEFT JOIN api_configurationitem c ON c.id = sc.ci_id
        LEFT JOIN api_resourcestate st ON st.resource_id = sc.ci_id
        WHERE bs.id = ANY (p_service_ids)
        GROUP BY bs.id
    ) x
    WHERE b.id = x.id AND b.current_status IS DISTINCT FROM x.status
$$;

-- 9. Разбор события: идентификатор, карантин, ремонт, затем обычная логика.
CREATE OR REPLACE FUNCTION processing_handle_event(ev processing_incomingevent)
RETURNS text
LANGUAGE plpgsql AS $$
DECLARE
    ci api_configurationitem%ROWTYPE;
    ci_id bigint;
    sys_id bigint;
    mw_id bigint;
BEGIN
    ci_id := processing_resolve_ci(
        ev.source, ev.identifier_type, ev.identifier_value, ev.resource_name
    );

    IF ci_id IS NULL THEN
        sys_id := processing_monitoring_system(ev.source);
        INSERT INTO api_unmatchedevent
            (incoming_event_id, monitoring_system_id, id_type, id_value, resource_name,
             kind, title, severity, payload, received_at, status, resolution_note)
        VALUES
            (ev.id, sys_id, coalesce(ev.identifier_type, ''), coalesce(ev.identifier_value, ''),
             ev.resource_name, ev.kind, ev.title, ev.severity, ev.payload,
             ev.received_at, 'open', '')
        ON CONFLICT (incoming_event_id) DO UPDATE
        SET monitoring_system_id = EXCLUDED.monitoring_system_id,
            id_type = EXCLUDED.id_type,
            id_value = EXCLUDED.id_value,
            resource_name = EXCLUDED.resource_name,
            kind = EXCLUDED.kind,
            title = EXCLUDED.title,
            severity = EXCLUDED.severity,
            payload = EXCLUDED.payload,
            received_at = EXCLUDED.received_at
        WHERE api_unmatchedevent.status = 'open';
        RETURN 'unmatched';
    END IF;

    SELECT * INTO ci FROM api_configurationitem WHERE id = ci_id;

    IF ev.kind = 'recovery' THEN
        PERFORM processing_handle_recovery(ev, ci);
        PERFORM processing_update_event_parse(ev, ci.id);
        PERFORM processing_apply_ci_status(
            ci.id, processing_derive_ci_status(ci.id, 'ok')
        );
        RETURN 'recovery';
    END IF;

    mw_id := processing_maintenance_window(ci.id, ev.received_at);
    IF mw_id IS NOT NULL THEN
        sys_id := processing_monitoring_system(ev.source);
        INSERT INTO api_event
            (monitoring_system_id, ci_id, incident_id, fingerprint, title, severity,
             status, labels, event_time, last_seen_at, resolved_at, dedup_count,
             received_at, raw_payload, parse_status, parse_missing, is_flapping,
             suppressed_reason)
        VALUES
            (sys_id, ci.id, NULL, left(ev.external_id, 64), ev.title, ev.severity,
             'suppressed', NULL, ev.received_at, ev.received_at, NULL, 1,
             clock_timestamp(), ev.payload, coalesce(ev.parse_status, 'ok'),
             coalesce(ev.parse_missing, '[]'::jsonb), false, 'maintenance');
        RETURN 'suppressed';
    END IF;

    PERFORM processing_handle_problem(ev, ci);
    PERFORM processing_update_event_parse(ev, ci.id);
    PERFORM processing_apply_ci_status(
        ci.id,
        processing_derive_ci_status(
            ci.id,
            CASE WHEN ev.severity = 'critical' THEN 'down' ELSE 'degraded' END
        )
    );
    RETURN 'attached';
END
$$;

-- 10. Перенос пачки в поток с новыми полями.
CREATE OR REPLACE FUNCTION processing_stream_ingest(p_limit integer DEFAULT 1000)
RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE
    inserted integer;
BEGIN
    p_limit := coalesce(p_limit, 1000);
    IF p_limit < 1 THEN
        p_limit := 1000;
    END IF;

    WITH batch AS (
        UPDATE processing_incomingevent AS i
        SET enqueued_at = clock_timestamp()
        WHERE i.id IN (
            SELECT id
            FROM processing_incomingevent
            WHERE status = 'new' AND enqueued_at IS NULL
            ORDER BY received_at, id
            LIMIT p_limit
            FOR UPDATE SKIP LOCKED
        )
        RETURNING i.*
    )
    INSERT INTO processing_eventstream
        (incoming_id, source, external_id, kind, resource_name, title, severity,
         received_at, payload, identifier_type, identifier_value, parse_status,
         parse_missing)
    SELECT id, source, external_id, kind, resource_name, title, severity,
           received_at, coalesce(payload, '{}'::jsonb), identifier_type,
           identifier_value, parse_status, coalesce(parse_missing, '[]'::jsonb)
    FROM batch
    ORDER BY received_at, id;

    GET DIAGNOSTICS inserted = ROW_COUNT;
    RETURN inserted;
END
$$;

-- 11. Кэш: ресурс ищется по идентификатору, а не только по имени.
CREATE OR REPLACE FUNCTION processing_cache_fill(p_limit integer DEFAULT 1000)
RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE
    cached integer;
BEGIN
    p_limit := coalesce(p_limit, 1000);
    IF p_limit < 1 THEN
        p_limit := 1000;
    END IF;

    WITH batch AS (
        SELECT s.stream_id
        FROM processing_eventstream s
        JOIN processing_incomingevent i ON i.id = s.incoming_id
        WHERE i.status = 'new'
          AND NOT EXISTS (
              SELECT 1 FROM processing_eventcache c WHERE c.stream_id = s.stream_id
          )
        ORDER BY s.received_at, s.stream_id
        LIMIT p_limit
        FOR UPDATE OF s SKIP LOCKED
    )
    INSERT INTO processing_eventcache
        (stream_id, incoming_id, source, external_id, kind, resource_name, title,
         severity, received_at, payload, ci_id, identifier_type, identifier_value,
         parse_status, parse_missing)
    SELECT s.stream_id, s.incoming_id, s.source, s.external_id, s.kind,
           s.resource_name, s.title, s.severity, s.received_at, s.payload,
           processing_resolve_ci(
               s.source, s.identifier_type, s.identifier_value, s.resource_name
           ),
           s.identifier_type, s.identifier_value, s.parse_status, s.parse_missing
    FROM batch b
    JOIN processing_eventstream s ON s.stream_id = b.stream_id
    ON CONFLICT (stream_id) DO NOTHING;

    GET DIAGNOSTICS cached = ROW_COUNT;
    RETURN cached;
END
$$;

-- 12. Применение кэша: unmatched и suppressed получают свои статусы.
CREATE OR REPLACE FUNCTION processing_cache_apply(p_limit integer DEFAULT 1000)
RETURNS TABLE (processed integer, failed integer, archived integer)
LANGUAGE plpgsql AS $$
DECLARE
    c processing_eventcache%ROWTYPE;
    ev processing_incomingevent%ROWTYPE;
    handled text;
    message text;
    done_streams bigint[] := '{}';
    n_processed integer := 0;
    n_failed integer := 0;
    n_archived integer := 0;
BEGIN
    p_limit := coalesce(p_limit, 1000);
    IF p_limit < 1 THEN
        p_limit := 1000;
    END IF;

    PERFORM pg_advisory_xact_lock(__LOCK_ID__);

    FOR c IN
        SELECT *
        FROM processing_eventcache
        ORDER BY received_at, stream_id
        LIMIT p_limit
        FOR UPDATE
    LOOP
        done_streams := done_streams || c.stream_id;
        handled := NULL;
        message := '';

        BEGIN
            ev := jsonb_populate_record(NULL::processing_incomingevent, to_jsonb(c));
            -- В кэше колонка называется incoming_id, а обработчик ждет id.
            ev.id := c.incoming_id;
            handled := processing_handle_event(ev);
        EXCEPTION WHEN OTHERS THEN
            GET STACKED DIAGNOSTICS message = MESSAGE_TEXT;
            handled := 'failed';
        END;

        UPDATE processing_eventcache
        SET state = CASE WHEN handled = 'failed' THEN 'failed' ELSE 'done' END,
            result = handled,
            error = left(coalesce(message, ''), 1000)
        WHERE cache_id = c.cache_id;

        UPDATE processing_incomingevent
        SET status = CASE handled
                         WHEN 'attached' THEN 'attached'
                         WHEN 'recovery' THEN 'recovered'
                         WHEN 'unmatched' THEN 'unmatched'
                         WHEN 'suppressed' THEN 'suppressed'
                         ELSE 'failed'
                     END,
            processed_at = CASE WHEN handled = 'failed' THEN NULL ELSE clock_timestamp() END,
            error = CASE WHEN handled = 'failed' THEN left(coalesce(message, ''), 1000) ELSE '' END,
            attempts = attempts + 1
        WHERE id = c.incoming_id;

        IF handled = 'failed' THEN
            n_failed := n_failed + 1;
        ELSE
            n_processed := n_processed + 1;
        END IF;
    END LOOP;

    IF cardinality(done_streams) > 0 THEN
        WITH moved AS (
            DELETE FROM processing_eventstream s
            WHERE s.stream_id = ANY (done_streams)
            RETURNING s.*
        )
        INSERT INTO processing_eventarchive
            (stream_id, incoming_id, source, external_id, kind, resource_name, title,
             severity, received_at, payload, result, error, identifier_type,
             identifier_value, parse_status, parse_missing)
        SELECT m.stream_id, m.incoming_id, m.source, m.external_id, m.kind,
               m.resource_name, m.title, m.severity, m.received_at, m.payload,
               cache.result, cache.error, m.identifier_type, m.identifier_value,
               m.parse_status, m.parse_missing
        FROM moved m
        LEFT JOIN processing_eventcache cache ON cache.stream_id = m.stream_id;

        GET DIAGNOSTICS n_archived = ROW_COUNT;

        DELETE FROM processing_eventcache
        WHERE stream_id = ANY (done_streams);
    END IF;

    processed := n_processed;
    failed := n_failed;
    archived := n_archived;
    RETURN NEXT;
END
$$;

-- 13. Триггер проверки: история, пересчет статуса CI и сервисов.
CREATE OR REPLACE FUNCTION processing_cicheck_after_change()
RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.state = OLD.state THEN
        RETURN NEW;
    END IF;

    INSERT INTO api_cicheckhistory
        (ci_id, check_type, state, changed_at, monitoring_system_id, message)
    VALUES
        (NEW.ci_id, NEW.check_type, NEW.state, NEW.changed_at,
         NEW.monitoring_system_id, NEW.message)
    ON CONFLICT DO NOTHING;

    PERFORM processing_apply_ci_status(
        NEW.ci_id,
        processing_derive_ci_status(NEW.ci_id, NEW.state)
    );
    RETURN NEW;
END
$$;

DROP TRIGGER IF EXISTS api_cicheck_change ON api_cicheck;
CREATE TRIGGER api_cicheck_change
AFTER INSERT OR UPDATE OF state ON api_cicheck
FOR EACH ROW EXECUTE FUNCTION processing_cicheck_after_change();

-- 14. Переходы событий и мигание.
CREATE OR REPLACE FUNCTION processing_event_transition_trigger()
RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    prev_status text;
    v_threshold int := coalesce(
        nullif(current_setting('processing.flap_threshold', true), ''), '5'
    )::int;
    v_window_minutes int := coalesce(
        nullif(current_setting('processing.flap_window_minutes', true), ''), '60'
    )::int;
    v_flap_count int;
    v_was_flapping boolean;
BEGIN
    IF NEW.ci_id IS NULL OR NEW.status = 'suppressed' THEN
        RETURN NEW;
    END IF;

    SELECT e.status INTO prev_status
    FROM api_event e
    WHERE e.ci_id = NEW.ci_id
      AND e.monitoring_system_id = NEW.monitoring_system_id
      AND e.id <> NEW.id
      AND e.event_time <= NEW.event_time
      AND e.status <> 'suppressed'
    ORDER BY e.event_time DESC, e.id DESC
    LIMIT 1;

    IF prev_status IS NULL THEN
        prev_status := 'none';
    END IF;

    IF prev_status IS DISTINCT FROM NEW.status THEN
        INSERT INTO api_eventtransition
            (event_id, ci_id, monitoring_system_id, from_status, to_status, at)
        VALUES
            (NEW.id, NEW.ci_id, NEW.monitoring_system_id, prev_status,
             NEW.status, NEW.event_time)
        ON CONFLICT DO NOTHING;
    END IF;

    SELECT count(*) INTO v_flap_count
    FROM api_eventtransition t
    WHERE t.ci_id = NEW.ci_id
      AND t.at >= NEW.event_time - make_interval(mins => v_window_minutes);

    SELECT s.is_flapping INTO v_was_flapping
    FROM api_cistability s
    WHERE s.ci_id = NEW.ci_id AND s.window_minutes = v_window_minutes
    LIMIT 1;

    INSERT INTO api_cistability
        (ci_id, window_minutes, window_start, window_end, flap_count,
         is_flapping, updated_at)
    VALUES
        (NEW.ci_id, v_window_minutes,
         NEW.event_time - make_interval(mins => v_window_minutes),
         NEW.event_time, v_flap_count, v_flap_count >= v_threshold, clock_timestamp())
    ON CONFLICT (ci_id, window_minutes) DO UPDATE
    SET window_start = EXCLUDED.window_start,
        window_end = EXCLUDED.window_end,
        flap_count = EXCLUDED.flap_count,
        is_flapping = EXCLUDED.is_flapping,
        updated_at = clock_timestamp();

    IF v_flap_count >= v_threshold
       AND coalesce(v_was_flapping, false) = false
       AND NEW.incident_id IS NOT NULL THEN
        IF NOT EXISTS (
            SELECT 1 FROM api_incidenttimeline t
            WHERE t.incident_id = NEW.incident_id
              AND t.text LIKE 'Источник нестабилен%'
        ) THEN
            PERFORM processing_history(
                NEW.incident_id,
                'Источник нестабилен: ' || v_flap_count || ' смен состояния за '
                || v_window_minutes || ' мин. Уведомления по каждому событию подавлены.'
            );
        END IF;
    END IF;

    RETURN NEW;
END
$$;

DROP TRIGGER IF EXISTS api_event_transition ON api_event;
CREATE TRIGGER api_event_transition
AFTER INSERT ON api_event
FOR EACH ROW EXECUTE FUNCTION processing_event_transition_trigger();

-- 15. Карантин discovery/import вне утвержденного плана.
CREATE OR REPLACE FUNCTION processing_configurationitem_onboard_trigger()
RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    plan_id bigint;
BEGIN
    IF NEW.discovery_source IN ('discovery', 'import')
       AND NEW.onboarding_plan_id IS NULL THEN
        plan_id := processing_onboarding_plan(
            NEW.name, NEW.ip_address, NEW.ci_class_id, clock_timestamp()
        );
        IF plan_id IS NOT NULL THEN
            NEW.onboarding_plan_id := plan_id;
            IF NEW.lifecycle_status = 'pending' THEN
                NEW.lifecycle_status := 'active';
            END IF;
        ELSIF NEW.lifecycle_status = 'active' THEN
            NEW.lifecycle_status := 'pending';
        END IF;
    END IF;
    RETURN NEW;
END
$$;

DROP TRIGGER IF EXISTS api_configurationitem_onboard ON api_configurationitem;
CREATE TRIGGER api_configurationitem_onboard
BEFORE INSERT ON api_configurationitem
FOR EACH ROW EXECUTE FUNCTION processing_configurationitem_onboard_trigger();

-- 16. Правила по умолчанию: ping упал, агент жив — degraded; упали оба — down.
INSERT INTO api_cistatusrule
    (name, ci_class_id, conditions, result_status, priority, is_active, description)
SELECT v.name, NULL, v.conditions::jsonb, v.result_status, v.priority, true, v.description
FROM (VALUES
    ('Ping упал, агент жив',
     '[{"check_type":"ping","state":"down"},{"check_type":"agent","state":"ok"}]',
     'degraded', 200,
     'Ресурс отвечает агенту, но не отвечает на ping: частичная деградация.'),
    ('Ping и агент упали',
     '[{"check_type":"ping","state":"down"},{"check_type":"agent","state":"down"}]',
     'down', 210,
     'Не отвечают ни ping, ни агент: ресурс недоступен.')
) AS v(name, conditions, result_status, priority, description)
WHERE NOT EXISTS (SELECT 1 FROM api_cistatusrule);
""".replace('__LOCK_ID__', str(GROUPING_LOCK_ID))

REVERSE_SQL = r"""
-- Колонки, которые forward добавил в таблицы без Django-моделей.
ALTER TABLE processing_eventstream
    DROP COLUMN IF EXISTS identifier_type,
    DROP COLUMN IF EXISTS identifier_value,
    DROP COLUMN IF EXISTS parse_status,
    DROP COLUMN IF EXISTS parse_missing;

ALTER TABLE processing_eventcache
    DROP COLUMN IF EXISTS identifier_type,
    DROP COLUMN IF EXISTS identifier_value,
    DROP COLUMN IF EXISTS parse_status,
    DROP COLUMN IF EXISTS parse_missing;

ALTER TABLE processing_eventarchive
    DROP COLUMN IF EXISTS identifier_type,
    DROP COLUMN IF EXISTS identifier_value,
    DROP COLUMN IF EXISTS parse_status,
    DROP COLUMN IF EXISTS parse_missing;

-- Новые триггеры и функции больше не нужны.
DROP TRIGGER IF EXISTS api_configurationitem_onboard ON api_configurationitem;
DROP FUNCTION IF EXISTS processing_configurationitem_onboard_trigger();
DROP TRIGGER IF EXISTS api_event_transition ON api_event;
DROP FUNCTION IF EXISTS processing_event_transition_trigger();
DROP TRIGGER IF EXISTS api_cicheck_change ON api_cicheck;
DROP FUNCTION IF EXISTS processing_cicheck_after_change();

DROP FUNCTION IF EXISTS processing_refresh_service_availability(bigint, timestamptz, timestamptz);
DROP FUNCTION IF EXISTS processing_maintenance_seconds(bigint, timestamptz, timestamptz);
DROP FUNCTION IF EXISTS processing_update_event_parse(processing_incomingevent, bigint);
DROP FUNCTION IF EXISTS processing_onboarding_plan(text, inet, bigint, timestamptz);
DROP FUNCTION IF EXISTS processing_maintenance_window(bigint, timestamptz);
DROP FUNCTION IF EXISTS processing_apply_ci_status(bigint, text);
DROP FUNCTION IF EXISTS processing_derive_ci_status(bigint, text);
DROP FUNCTION IF EXISTS processing_resolve_ci(text, text, text, text);

-- Возвращаем функции конвейера из миграций 0005 и 0006.
CREATE OR REPLACE FUNCTION processing_update_service_statuses(p_service_ids bigint[]) RETURNS void
LANGUAGE sql AS $$
    UPDATE api_businessservice b
    SET current_status = x.status
    FROM (
        SELECT bs.id,
               CASE
                   WHEN bool_or(st.is_failing AND st.severity = 'critical') THEN 'down'
                   WHEN bool_or(st.is_failing) THEN 'degraded'
                   ELSE 'ok'
               END AS status
        FROM api_businessservice bs
        LEFT JOIN api_serviceci sc ON sc.service_id = bs.id
        LEFT JOIN api_resourcestate st ON st.resource_id = sc.ci_id
        WHERE bs.id = ANY (p_service_ids)
        GROUP BY bs.id
    ) x
    WHERE b.id = x.id AND b.current_status IS DISTINCT FROM x.status
$$;

CREATE OR REPLACE FUNCTION processing_handle_event(ev processing_incomingevent) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE
    ci api_configurationitem%ROWTYPE;
BEGIN
    SELECT * INTO ci FROM api_configurationitem WHERE name = ev.resource_name ORDER BY id LIMIT 1;
    IF NOT FOUND THEN
        RETURN 'unknown_resource';
    END IF;
    IF ev.kind = 'recovery' THEN
        PERFORM processing_handle_recovery(ev, ci);
        RETURN 'recovery';
    END IF;
    PERFORM processing_handle_problem(ev, ci);
    RETURN 'attached';
END
$$;

CREATE OR REPLACE FUNCTION processing_stream_ingest(p_limit integer DEFAULT 1000)
RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE
    inserted integer;
BEGIN
    p_limit := coalesce(p_limit, 1000);
    IF p_limit < 1 THEN
        p_limit := 1000;
    END IF;

    WITH batch AS (
        UPDATE processing_incomingevent AS i
        SET enqueued_at = clock_timestamp()
        WHERE i.id IN (
            SELECT id
            FROM processing_incomingevent
            WHERE status = 'new' AND enqueued_at IS NULL
            ORDER BY received_at, id
            LIMIT p_limit
            FOR UPDATE SKIP LOCKED
        )
        RETURNING i.*
    )
    INSERT INTO processing_eventstream
        (incoming_id, source, external_id, kind, resource_name, title, severity,
         received_at, payload)
    SELECT id, source, external_id, kind, resource_name, title, severity,
           received_at, coalesce(payload, '{}'::jsonb)
    FROM batch
    ORDER BY received_at, id;

    GET DIAGNOSTICS inserted = ROW_COUNT;
    RETURN inserted;
END
$$;

CREATE OR REPLACE FUNCTION processing_cache_fill(p_limit integer DEFAULT 1000)
RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE
    cached integer;
BEGIN
    p_limit := coalesce(p_limit, 1000);
    IF p_limit < 1 THEN
        p_limit := 1000;
    END IF;

    WITH batch AS (
        SELECT s.stream_id
        FROM processing_eventstream s
        JOIN processing_incomingevent i ON i.id = s.incoming_id
        WHERE i.status = 'new'
          AND NOT EXISTS (
              SELECT 1 FROM processing_eventcache c WHERE c.stream_id = s.stream_id
          )
        ORDER BY s.received_at, s.stream_id
        LIMIT p_limit
        FOR UPDATE OF s SKIP LOCKED
    )
    INSERT INTO processing_eventcache
        (stream_id, incoming_id, source, external_id, kind, resource_name, title,
         severity, received_at, payload, ci_id)
    SELECT s.stream_id, s.incoming_id, s.source, s.external_id, s.kind,
           s.resource_name, s.title, s.severity, s.received_at, s.payload,
           (
               SELECT ci.id
               FROM api_configurationitem ci
               WHERE ci.name = s.resource_name
               ORDER BY ci.id
               LIMIT 1
           )
    FROM batch b
    JOIN processing_eventstream s ON s.stream_id = b.stream_id
    ON CONFLICT (stream_id) DO NOTHING;

    GET DIAGNOSTICS cached = ROW_COUNT;
    RETURN cached;
END
$$;

CREATE OR REPLACE FUNCTION processing_cache_apply(p_limit integer DEFAULT 1000)
RETURNS TABLE (processed integer, failed integer, archived integer)
LANGUAGE plpgsql AS $$
DECLARE
    c processing_eventcache%ROWTYPE;
    ev processing_incomingevent%ROWTYPE;
    handled text;
    message text;
    done_streams bigint[] := '{}';
    n_processed integer := 0;
    n_failed integer := 0;
    n_archived integer := 0;
BEGIN
    p_limit := coalesce(p_limit, 1000);
    IF p_limit < 1 THEN
        p_limit := 1000;
    END IF;

    PERFORM pg_advisory_xact_lock(__LOCK_ID__);

    FOR c IN
        SELECT *
        FROM processing_eventcache
        ORDER BY received_at, stream_id
        LIMIT p_limit
        FOR UPDATE
    LOOP
        done_streams := done_streams || c.stream_id;
        handled := NULL;
        message := '';

        BEGIN
            IF c.ci_id IS NULL THEN
                handled := 'unknown_resource';
            ELSE
                ev := jsonb_populate_record(NULL::processing_incomingevent, to_jsonb(c));
                handled := processing_handle_event(ev);
            END IF;
        EXCEPTION WHEN OTHERS THEN
            GET STACKED DIAGNOSTICS message = MESSAGE_TEXT;
            handled := 'failed';
        END;

        UPDATE processing_eventcache
        SET state = CASE WHEN handled = 'failed' THEN 'failed' ELSE 'done' END,
            result = handled,
            error = left(coalesce(message, ''), 1000)
        WHERE cache_id = c.cache_id;

        UPDATE processing_incomingevent
        SET status = CASE handled
                         WHEN 'attached' THEN 'attached'
                         WHEN 'recovery' THEN 'recovered'
                         WHEN 'unknown_resource' THEN 'unknown_resource'
                         ELSE 'failed'
                     END,
            processed_at = CASE WHEN handled = 'failed' THEN NULL ELSE clock_timestamp() END,
            error = CASE WHEN handled = 'failed' THEN left(coalesce(message, ''), 1000) ELSE '' END,
            attempts = attempts + 1
        WHERE id = c.incoming_id;

        IF handled = 'failed' THEN
            n_failed := n_failed + 1;
        ELSE
            n_processed := n_processed + 1;
        END IF;
    END LOOP;

    IF cardinality(done_streams) > 0 THEN
        WITH moved AS (
            DELETE FROM processing_eventstream s
            WHERE s.stream_id = ANY (done_streams)
            RETURNING s.*
        )
        INSERT INTO processing_eventarchive
            (stream_id, incoming_id, source, external_id, kind, resource_name, title,
             severity, received_at, payload, result, error)
        SELECT m.stream_id, m.incoming_id, m.source, m.external_id, m.kind,
               m.resource_name, m.title, m.severity, m.received_at, m.payload,
               cache.result, cache.error
        FROM moved m
        LEFT JOIN processing_eventcache cache ON cache.stream_id = m.stream_id;

        GET DIAGNOSTICS n_archived = ROW_COUNT;

        DELETE FROM processing_eventcache
        WHERE stream_id = ANY (done_streams);
    END IF;

    processed := n_processed;
    failed := n_failed;
    archived := n_archived;
    RETURN NEXT;
END
$$;
""".replace('__LOCK_ID__', str(GROUPING_LOCK_ID))


class Migration(migrations.Migration):

    dependencies = [
        ('processing', '0006_event_pipeline'),
        ('api', '0003_configurationitem_current_status_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='incomingevent',
            name='identifier_type',
            field=models.CharField(default='hostname', max_length=20),
        ),
        migrations.AddField(
            model_name='incomingevent',
            name='identifier_value',
            field=models.CharField(blank=True, max_length=300),
        ),
        migrations.AddField(
            model_name='incomingevent',
            name='parse_missing',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name='incomingevent',
            name='parse_status',
            field=models.CharField(
                choices=[('ok', 'Разобрано полностью'), ('partial', 'Разобрано частично'),
                         ('failed', 'Не разобрано')],
                default='ok',
                max_length=10,
            ),
        ),
        migrations.AlterField(
            model_name='incomingevent',
            name='status',
            field=models.CharField(
                choices=[('new', 'Принято'), ('attached', 'Обработано'),
                         ('recovered', 'Восстановление обработано'),
                         ('unmatched', 'Ресурс не сопоставлен'),
                         ('suppressed', 'Подавлено ремонтом'),
                         ('unknown_resource', 'Ресурса нет в каталоге'),
                         ('failed', 'Ошибка обработки')],
                default='new',
                max_length=20,
            ),
        ),
        migrations.RunSQL([FORWARD_SQL], [REVERSE_SQL]),
    ]
