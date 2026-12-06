-- First appearance in a study task. Legacy dates are estimates, not an audit log.
CREATE TABLE memorize_vocabulary_17day_v11 (
    word_id INTEGER PRIMARY KEY REFERENCES words(id) ON DELETE CASCADE,
    group_number INTEGER NOT NULL CHECK(group_number>0),
    stage INTEGER NOT NULL DEFAULT 1 CHECK(stage IN (0,1,2,4,7,15)),
    morning_done INTEGER NOT NULL DEFAULT 0 CHECK(morning_done IN (0,1)),
    afternoon_done INTEGER NOT NULL DEFAULT 0 CHECK(afternoon_done IN (0,1)),
    last_completed_on TEXT,
    create_day TEXT NOT NULL CHECK(
        length(create_day)=10 AND create_day BETWEEN '0001-01-01' AND '9999-12-31'
        AND date(create_day,'+0 days') IS NOT NULL
        AND date(create_day,'+0 days')=create_day),
    CHECK(morning_done+afternoon_done<=1),
    CHECK((stage=1 AND last_completed_on IS NULL) OR
          (stage<>1 AND last_completed_on IS NOT NULL)),
    CHECK(stage<>0 OR (morning_done=0 AND afternoon_done=0))
);
INSERT INTO memorize_vocabulary_17day_v11
    (word_id,group_number,stage,morning_done,afternoon_done,last_completed_on,create_day)
SELECT word_id,group_number,stage,morning_done,afternoon_done,last_completed_on,
    MIN(
        date('now','+8 hours','-5 hours',printf('-%d days',CASE stage WHEN 0 THEN 16 ELSE stage END)),
        COALESCE(date(last_completed_on,printf('-%d days',CASE stage
            WHEN 4 THEN 1 WHEN 7 THEN 3 WHEN 15 THEN 6 WHEN 0 THEN 14 ELSE 0 END)),
            date('now','+8 hours','-5 hours',printf('-%d days',CASE stage WHEN 0 THEN 16 ELSE stage END)))
    )
FROM memorize_vocabulary_17day;
DROP TABLE memorize_vocabulary_17day;
ALTER TABLE memorize_vocabulary_17day_v11 RENAME TO memorize_vocabulary_17day;
CREATE INDEX study_due ON memorize_vocabulary_17day(stage,last_completed_on);
