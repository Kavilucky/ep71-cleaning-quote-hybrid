-- Эпизод 71, пример. SQL на живом PostgreSQL не запускался: проверьте на тестовой базе.
-- Выполняется только при первом запуске пустой базы.

CREATE TABLE staff (
  chat_id bigint PRIMARY KEY,                 -- номер личного чата технолога с ботом
  name    text NOT NULL,
  active  boolean NOT NULL DEFAULT true
);
-- Замените номер на свой.
-- INSERT INTO staff (chat_id, name) VALUES (111111111, 'Старший технолог');

CREATE TABLE requests (
  id          bigserial PRIMARY KEY,
  client_chat bigint NOT NULL,
  status      text NOT NULL DEFAULT 'collecting'
              CHECK (status IN ('collecting', 'processing', 'preview', 'sent', 'approved', 'declined', 'cancelled')),
  photos      jsonb NOT NULL DEFAULT '[]',
  voices      jsonb NOT NULL DEFAULT '[]',
  notes       text NOT NULL DEFAULT '',       -- что клиент дописал текстом
  voice_text  text NOT NULL DEFAULT '',
  explanation text NOT NULL DEFAULT '',
  quote       jsonb NOT NULL DEFAULT '{}',
  flags       jsonb NOT NULL DEFAULT '[]',
  notified    boolean NOT NULL DEFAULT false,
  created_at  timestamptz NOT NULL DEFAULT now()
);
-- у одного клиента не больше одной незакрытой заявки
CREATE UNIQUE INDEX one_open ON requests (client_chat) WHERE status IN ('collecting', 'processing', 'preview');

CREATE TABLE services (
  code   text PRIMARY KEY CHECK (code ~ '^[A-Za-z0-9._-]{1,40}$'),
  name   text NOT NULL,
  price  numeric(12,2) NOT NULL CHECK (price > 0),
  active boolean NOT NULL DEFAULT true
);

CREATE TABLE synonyms (
  word text NOT NULL,                         -- нормализованное название мебели словами клиента
  code text NOT NULL REFERENCES services ON DELETE CASCADE,
  PRIMARY KEY (word, code)
);

CREATE TABLE fabrics (
  code      text PRIMARY KEY CHECK (code ~ '^[A-Za-z0-9._-]{1,40}$'),
  name      text NOT NULL,
  keys      text NOT NULL,                    -- как волокно пишут на бирке, через запятую
  coef      numeric(4,2) NOT NULL CHECK (coef > 0 AND coef <= 10),
  risky     boolean NOT NULL,
  chemistry text NOT NULL DEFAULT '',         -- допуски химии для технолога
  active    boolean NOT NULL DEFAULT true
);

CREATE TABLE chemicals (
  word text PRIMARY KEY                       -- основа названия бытового средства
);

CREATE TABLE actions (
  id         bigserial PRIMARY KEY,
  request_id bigint NOT NULL REFERENCES requests ON DELETE CASCADE,
  chat_id    bigint NOT NULL,                 -- 0: отправлено без технолога (только TECH_FOR_ALL=false)
  action     text NOT NULL,
  detail     text NOT NULL DEFAULT '',
  at         timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE processed_updates (
  update_id bigint PRIMARY KEY,
  seen_at   timestamptz NOT NULL DEFAULT now()
);

CREATE FUNCTION say(p_chat bigint, p_text text) RETURNS jsonb LANGUAGE sql AS $$
  SELECT jsonb_build_object('event', 'none', 'replies', jsonb_build_array(jsonb_build_object('chat_id', p_chat, 'text', p_text)));
$$;

CREATE FUNCTION is_staff(p_chat bigint) RETURNS boolean LANGUAGE sql AS $$
  SELECT EXISTS (SELECT 1 FROM staff WHERE chat_id = p_chat AND active);
$$;

CREATE FUNCTION request_state(p_request bigint, p_event text) RETURNS jsonb LANGUAGE sql AS $$
  SELECT jsonb_build_object(
    'event', p_event, 'request_id', r.id, 'status', r.status, 'client_chat', r.client_chat,
    'staff', COALESCE((SELECT jsonb_agg(s.chat_id ORDER BY s.chat_id) FROM staff s WHERE s.active), '[]'::jsonb),
    'photos', r.photos, 'voice_text', r.voice_text, 'explanation', r.explanation, 'quote', r.quote, 'flags', r.flags)
  FROM requests r WHERE r.id = p_request;
$$;

CREATE FUNCTION start_analysis(p_request bigint, p_chat bigint) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
  r requests%ROWTYPE;
BEGIN
  UPDATE requests SET status = 'processing' WHERE id = p_request AND status IN ('collecting', 'preview') RETURNING * INTO r;
  IF r.id IS NULL THEN
    RETURN jsonb_build_object('event', 'none');
  END IF;
  RETURN say(p_chat, format('Заявка №%s: получили, разбираем. Это может занять несколько минут.', r.id))
    || jsonb_build_object('next', 'analyze', 'request',
         jsonb_build_object('id', r.id, 'photos', r.photos, 'voices', r.voices, 'notes', r.notes));
END $$;

-- Входящее сообщение. Любой личный чат может быть клиентом; команды правок принимаются только от технолога.
CREATE FUNCTION handle_message(p_chat bigint, p_update bigint, p_kind text, p_file text, p_text text)
RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
  r requests%ROWTYPE;
  f text[];
  n int;
BEGIN
  INSERT INTO processed_updates (update_id) VALUES (p_update) ON CONFLICT DO NOTHING;
  IF NOT FOUND THEN
    RETURN jsonb_build_object('event', 'none');
  END IF;

  IF p_kind IN ('item', 'fabric', 'chem', 'edit') THEN
    IF NOT is_staff(p_chat) THEN
      RETURN jsonb_build_object('event', 'none');
    END IF;
    IF p_kind = 'item' THEN
      f := regexp_match(p_text, '^(\d{1,15}) ([A-Za-z0-9._-]{1,40})( (\d{1,2}))?$');
      IF f IS NOT NULL THEN RETURN set_item(p_chat, f[1]::bigint, f[2], COALESCE(f[4], '1')::int); END IF;
    ELSIF p_kind = 'fabric' THEN
      f := regexp_match(p_text, '^(\d{1,15}) ([A-Za-z0-9._-]{1,40})$');
      IF f IS NOT NULL THEN RETURN set_fabric(p_chat, f[1]::bigint, f[2]); END IF;
    ELSIF p_kind = 'chem' THEN
      f := regexp_match(p_text, '^(\d{1,15}) (yes|no)$');
      IF f IS NOT NULL THEN RETURN set_chem(p_chat, f[1]::bigint, f[2]); END IF;
    ELSE
      f := regexp_match(p_text, '^(\d{1,15}) (.{10,600})$');
      IF f IS NOT NULL THEN RETURN edit_text(p_chat, f[1]::bigint, f[2]); END IF;
    END IF;
    RETURN say(p_chat, 'Формат: /item ЗАЯВКА КОД КОЛ-ВО, /fabric ЗАЯВКА КОД, /chem ЗАЯВКА yes|no, /text ЗАЯВКА ТЕКСТ');
  END IF;

  IF p_kind NOT IN ('photo', 'voice', 'note', 'done') THEN
    RETURN say(p_chat, 'Пришлите фото мебели и пятна и голосовое: что случилось и чем уже чистили.');
  END IF;

  SELECT * INTO r FROM requests WHERE client_chat = p_chat AND status IN ('collecting', 'processing', 'preview') FOR UPDATE;
  IF r.status = 'processing' THEN
    RETURN say(p_chat, 'Заявка разбирается. Пришлите дополнение через несколько минут.');
  END IF;

  IF r.id IS NULL THEN
    IF p_kind = 'done' THEN RETURN say(p_chat, 'Нечего отправлять: пришлите фото и голосовое.'); END IF;
    IF p_kind = 'note' THEN RETURN say(p_chat, 'Чтобы открыть заявку, пришлите фото мебели и пятна.'); END IF;
    -- защита от потока заявок из открытого бота
    IF (SELECT count(*) FROM requests WHERE client_chat = p_chat AND created_at > now() - interval '24 hours') >= 3 THEN
      RETURN say(p_chat, 'Сегодня заявок уже достаточно. Позвоните нам.');
    END IF;
    INSERT INTO requests (client_chat) VALUES (p_chat) RETURNING * INTO r;
  END IF;

  IF p_kind = 'photo' THEN
    IF jsonb_array_length(r.photos) >= 6 THEN RETURN say(p_chat, 'Фото уже достаточно.'); END IF;
    UPDATE requests SET photos = photos || jsonb_build_array(jsonb_build_object('file_id', p_file)) WHERE id = r.id RETURNING * INTO r;
  ELSIF p_kind = 'voice' THEN
    IF jsonb_array_length(r.voices) >= 4 THEN RETURN say(p_chat, 'Голосовых уже достаточно.'); END IF;
    UPDATE requests SET voices = voices || to_jsonb(p_file) WHERE id = r.id RETURNING * INTO r;
  ELSIF p_kind = 'note' THEN
    UPDATE requests SET notes = left(notes || ' ' || p_text, 1500) WHERE id = r.id RETURNING * INTO r;
  END IF;

  n := jsonb_array_length(r.photos);
  -- дополнение к уже разобранной заявке (бирка, ответ о химии) запускает разбор заново
  IF r.status = 'preview' OR p_kind = 'done' OR (n >= 1 AND jsonb_array_length(r.voices) >= 1) THEN
    RETURN start_analysis(r.id, p_chat);
  END IF;
  RETURN say(p_chat, format('Заявка №%s: фото %s, голосовых %s. Нужны фото и голосовое. Без голоса: напишите текстом и отправьте /done',
                            r.id, n, jsonb_array_length(r.voices)));
END $$;

-- Справочники для расчета: подходящие услуги, все ткани, словарь химии.
CREATE FUNCTION lookup_refs(p_item text) RETURNS jsonb LANGUAGE sql AS $$
  SELECT jsonb_build_object(
    'services', COALESCE((SELECT jsonb_agg(jsonb_build_object('code', s.code, 'name', s.name, 'price', s.price::text) ORDER BY s.code)
                 FROM synonyms y JOIN services s ON s.code = y.code AND s.active WHERE y.word = p_item), '[]'::jsonb),
    'fabrics', COALESCE((SELECT jsonb_agg(jsonb_build_object('code', code, 'name', name, 'keys', keys, 'coef', coef::text,
                 'risky', risky, 'chemistry', chemistry) ORDER BY code) FROM fabrics WHERE active), '[]'::jsonb),
    'chemicals', (SELECT jsonb_agg(word ORDER BY word) FROM chemicals));
$$;

CREATE FUNCTION save_request(p_request bigint, p_result jsonb) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
  r requests%ROWTYPE;
  first boolean;
BEGIN
  SELECT * INTO r FROM requests WHERE id = p_request FOR UPDATE;
  IF r.id IS NULL OR r.status <> 'processing' THEN
    RETURN jsonb_build_object('event', 'none');
  END IF;
  first := NOT r.notified;
  UPDATE requests SET status = 'preview', notified = true,
    photos      = CASE WHEN jsonb_typeof(p_result->'photos') = 'array' AND p_result->'photos' <> '[]'::jsonb
                       THEN p_result->'photos' ELSE photos END,
    voice_text  = COALESCE(p_result->>'voice_text', ''),
    explanation = COALESCE(p_result->>'explanation', ''),
    quote       = COALESCE(p_result->'quote', '{}'::jsonb),
    flags       = COALESCE(p_result->'flags', '["разбор не удался: нет ответа сервиса"]'::jsonb)
   WHERE id = p_request;
  -- без технолога только если это явно включено и нет ни одного замечания (риски и отсутствие бирки это замечания)
  IF p_result->>'auto' = 'true' AND p_result->'flags' = '[]'::jsonb THEN
    UPDATE requests SET status = 'sent' WHERE id = p_request;
    INSERT INTO actions (request_id, chat_id, action, detail) VALUES (p_request, 0, 'auto_send', (p_result->'quote')::text);
    RETURN request_state(p_request, 'sent');
  END IF;
  RETURN request_state(p_request, 'preview') || jsonb_build_object('notify', first);
END $$;

-- Кнопки. Строка заявки блокируется, поэтому двойное нажатие не отправит смету дважды.
CREATE FUNCTION decide(p_chat bigint, p_side text, p_action text, p_request bigint) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
  r requests%ROWTYPE;
  e text;
BEGIN
  SELECT * INTO r FROM requests WHERE id = p_request FOR UPDATE;
  IF r.id IS NULL THEN
    RETURN jsonb_build_object('event', 'none');
  END IF;

  IF p_side = 'c' THEN
    IF r.client_chat <> p_chat OR p_action NOT IN ('yes', 'no') THEN RETURN jsonb_build_object('event', 'none'); END IF;
    IF r.status <> 'sent' THEN RETURN say(p_chat, 'Ответ по этой смете уже принят или она отозвана.'); END IF;
    e := CASE p_action WHEN 'yes' THEN 'approved' ELSE 'declined' END;
    UPDATE requests SET status = e WHERE id = p_request;
    INSERT INTO actions (request_id, chat_id, action, detail) VALUES (p_request, p_chat, 'client_' || p_action, r.quote::text);
    RETURN request_state(p_request, e);
  END IF;

  IF NOT is_staff(p_chat) THEN
    RETURN jsonb_build_object('event', 'none');
  END IF;
  IF r.status <> 'preview' THEN
    RETURN say(p_chat, 'Эта заявка уже закрыта или еще разбирается.');
  END IF;
  IF p_action = 'send' THEN
    -- повторная проверка в базе: услуга, ткань, решение о химии и текст обязательны
    IF r.explanation = '' OR r.quote->'service'->>'price' IS NULL OR r.quote->'fabric'->>'coef' IS NULL
       OR COALESCE(r.quote->>'chem', '') NOT IN ('yes', 'no') THEN
      RETURN say(p_chat, 'Не отправлено: задайте услугу, ткань, решение о химии и текст.');
    END IF;
    e := 'sent';
  ELSIF p_action = 'tag' THEN
    INSERT INTO actions (request_id, chat_id, action) VALUES (p_request, p_chat, 'ask_tag');
    RETURN request_state(p_request, 'tag');
  ELSIF p_action = 'cancel' THEN
    e := 'cancelled';
  ELSE
    RETURN jsonb_build_object('event', 'none');
  END IF;
  UPDATE requests SET status = e WHERE id = p_request;
  INSERT INTO actions (request_id, chat_id, action, detail) VALUES (p_request, p_chat, p_action, r.quote::text);
  RETURN request_state(p_request, e);
END $$;

-- Ручные правки технолога. Цена и коэффициент всегда из справочников; сумму считает core.py.
CREATE FUNCTION patch_quote(p_chat bigint, p_request bigint, p_patch jsonb, p_action text) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
  r requests%ROWTYPE;
BEGIN
  SELECT * INTO r FROM requests WHERE id = p_request FOR UPDATE;
  IF NOT is_staff(p_chat) OR r.id IS NULL OR r.status <> 'preview' THEN RETURN say(p_chat, 'Эта заявка не ждет правок.'); END IF;
  UPDATE requests SET quote = quote || p_patch WHERE id = p_request;
  INSERT INTO actions (request_id, chat_id, action, detail) VALUES (p_request, p_chat, p_action, p_patch::text);
  RETURN request_state(p_request, 'preview');
END $$;

CREATE FUNCTION set_item(p_chat bigint, p_request bigint, p_code text, p_qty int) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
  s services%ROWTYPE;
BEGIN
  SELECT * INTO s FROM services WHERE code = p_code AND active;
  IF s.code IS NULL THEN RETURN say(p_chat, format('Кода услуги %s нет в прайсе.', p_code)); END IF;
  IF p_qty IS NULL OR p_qty < 1 OR p_qty > 10 THEN RETURN say(p_chat, 'Количество должно быть от 1 до 10.'); END IF;
  RETURN patch_quote(p_chat, p_request, jsonb_build_object('qty', p_qty::text, 'note', '',
    'service', jsonb_build_object('code', s.code, 'name', s.name, 'price', s.price::text)), 'item');
END $$;

CREATE FUNCTION set_fabric(p_chat bigint, p_request bigint, p_code text) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
  f fabrics%ROWTYPE;
BEGIN
  SELECT * INTO f FROM fabrics WHERE code = p_code AND active;
  IF f.code IS NULL THEN RETURN say(p_chat, format('Кода ткани %s нет в справочнике.', p_code)); END IF;
  RETURN patch_quote(p_chat, p_request, jsonb_build_object('fabric', jsonb_build_object('code', f.code, 'name', f.name,
    'coef', f.coef::text, 'risky', f.risky, 'chemistry', f.chemistry, 'source', 'технолог')), 'fabric');
END $$;

CREATE FUNCTION set_chem(p_chat bigint, p_request bigint, p_value text) RETURNS jsonb LANGUAGE sql AS $$
  SELECT patch_quote(p_chat, p_request, jsonb_build_object('chem', p_value), 'chem');
$$;

CREATE FUNCTION edit_text(p_chat bigint, p_request bigint, p_text text) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
  r requests%ROWTYPE;
BEGIN
  SELECT * INTO r FROM requests WHERE id = p_request FOR UPDATE;
  IF NOT is_staff(p_chat) OR r.id IS NULL OR r.status <> 'preview' THEN RETURN say(p_chat, 'Эта заявка не ждет правок.'); END IF;
  UPDATE requests SET explanation = p_text WHERE id = p_request;
  INSERT INTO actions (request_id, chat_id, action, detail) VALUES (p_request, p_chat, 'edit', p_text);
  RETURN request_state(p_request, 'preview');
END $$;
