-- Most lessons running at the same moment, over the last 90 days and the next 60 days.
WITH lessons AS (
    SELECT starts_at, ends_at FROM wahy_session
     WHERE kind = 'lesson' AND state NOT IN ('cancelled', 'rescheduled')
       AND starts_at BETWEEN now() - interval '90 days' AND now() + interval '60 days'
), ev AS (
    SELECT starts_at AS t, 1 AS d FROM lessons UNION ALL SELECT ends_at, -1 FROM lessons
), run AS (
    SELECT t, SUM(d) OVER (ORDER BY t, d ROWS UNBOUNDED PRECEDING) AS c FROM ev
)
SELECT 'PEAK lessons at once: ' || COALESCE(MAX(c), 0)
       || ' | lessons counted: ' || (SELECT COUNT(*) FROM lessons)
       || ' | first time it happens (UTC): ' || COALESCE((SELECT MIN(t)::text FROM run WHERE c = (SELECT MAX(c) FROM run)), '-')
  FROM run;
SELECT 'DURATION ' || duration_minutes || ' min: ' || COUNT(*) FROM wahy_session
 WHERE kind = 'lesson' GROUP BY duration_minutes ORDER BY COUNT(*) DESC LIMIT 5;
