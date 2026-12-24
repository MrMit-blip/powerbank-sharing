SELECT r.id AS "Аренда", u.login AS "Клиент", r.bank AS "Павербанк",
       s.name AS "Где взял", t.name AS "Где вернул",
       CASE WHEN r.finish IS NULL THEN 'На руках' ELSE 'Возвращён' END AS "Статус",
       r.start + interval '3 hours' AS "Выдача МСК",
       r.finish + interval '3 hours' AS "Возврат МСК"
FROM rental r
JOIN users u ON u.id = r.uid
JOIN station s ON s.id = r.origin
LEFT JOIN station t ON t.id = r.destination
ORDER BY r.id DESC
LIMIT 20;