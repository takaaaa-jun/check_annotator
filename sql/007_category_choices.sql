-- 一度だけ適用。既存の代表対応と履歴はそのまま保持する。
CREATE TABLE IF NOT EXISTS category_mapping_choices (
    mapping_id INT UNSIGNED NOT NULL PRIMARY KEY,
    target_keys JSON NOT NULL,
    FOREIGN KEY (mapping_id) REFERENCES category_replacement_mappings(mapping_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
