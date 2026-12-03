CREATE TABLE channels (id uuid PRIMARY KEY, name text, archived boolean DEFAULT false);
CREATE TABLE channel_members (id uuid PRIMARY KEY, channel_id uuid, member text, muted boolean);
CREATE TABLE messages (id uuid PRIMARY KEY, channel_id uuid, sender text, body text, sent_at timestamptz);
