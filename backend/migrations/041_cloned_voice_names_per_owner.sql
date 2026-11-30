-- O nome de uma voz clonada é único para cada dono, não no jogo inteiro:
-- duas pessoas podem ter uma "Clara", e uma não descobre os nomes da outra.
DROP INDEX IF EXISTS idx_cloned_voices_name;
CREATE UNIQUE INDEX IF NOT EXISTS idx_cloned_voices_owner_name
  ON cloned_voices(owner, name COLLATE NOCASE);
