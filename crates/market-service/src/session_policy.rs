use crate::{ServiceError, SessionRecord, SessionSource};
use chrono::{Datelike, NaiveDate, Offset, TimeZone, Utc, Weekday};
use chrono_tz::America::New_York;
use market_domain::{Candle, MarketSession, SessionStatus, Timeframe};

const WEEKLY_POLICY_REFERENCE: &str = "exness-xauusd-weekly-v1";
/// Exness server time is GMT+2 in winter (US standard time) and GMT+3 while
/// US daylight time is active: the daily break, Friday close and Sunday open
/// move one UTC hour earlier from the second Sunday in March to the first
/// Sunday in November. The candle history confirms the summer schedule
/// (21:00-22:00 UTC break, 22:00 UTC Sunday open).
const DAILY_BREAK_START_SECONDS: i64 = 21 * 3_600 + 58 * 60;
const DAILY_BREAK_END_SECONDS: i64 = 23 * 3_600 + 30;
const SUNDAY_OPEN_SECONDS: i64 = 23 * 3_600 + 60 + 30;
const DAYLIGHT_SHIFT_SECONDS: i64 = 3_600;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum CandleSessionClass {
    Tradable,
    NoTrading,
    Unknown,
}

#[derive(Clone, Copy, Debug, Default)]
pub struct TradableCandlePolicy;

impl TradableCandlePolicy {
    pub fn classify(&self, candle: &Candle, sessions: &[MarketSession]) -> CandleSessionClass {
        let Some(end) = candle.close_time.checked_add(1) else {
            return CandleSessionClass::Unknown;
        };
        self.classify_range(candle.open_time, end, sessions)
    }

    pub fn classify_range(
        &self,
        start_time: i64,
        end_time: i64,
        sessions: &[MarketSession],
    ) -> CandleSessionClass {
        if end_time <= start_time {
            return CandleSessionClass::Unknown;
        }
        let mut cursor = start_time;
        let mut has_regular = false;
        for session in sessions {
            if session.end_time <= cursor || session.start_time >= end_time {
                continue;
            }
            if session.start_time > cursor {
                return CandleSessionClass::Unknown;
            }
            has_regular |= session.status == SessionStatus::Regular;
            cursor = cursor.max(session.end_time.min(end_time));
            if cursor == end_time {
                return if has_regular {
                    CandleSessionClass::Tradable
                } else {
                    CandleSessionClass::NoTrading
                };
            }
        }
        CandleSessionClass::Unknown
    }

    /// The open of the first bar at or after `open_time` that this policy trades. `None` when
    /// session coverage runs out first, so nothing is assumed about the uncovered time.
    pub fn first_tradable_open(
        &self,
        timeframe: Timeframe,
        open_time: i64,
        sessions: &[MarketSession],
    ) -> Option<i64> {
        let mut open = open_time;
        loop {
            let end = open.checked_add(timeframe.duration_ms())?;
            match self.classify_range(open, end, sessions) {
                CandleSessionClass::Tradable => return Some(open),
                CandleSessionClass::NoTrading => open = end,
                CandleSessionClass::Unknown => return None,
            }
        }
    }
}

#[derive(Clone, Copy, Debug, Default)]
pub struct ExnessSessionGenerator;

impl ExnessSessionGenerator {
    pub fn generate(
        &self,
        start_time: i64,
        end_time: i64,
        source_event_time: i64,
    ) -> Result<Vec<SessionRecord>, ServiceError> {
        if end_time <= start_time {
            return Err(ServiceError::InvalidData(
                "session generation end must be later than start".to_owned(),
            ));
        }
        let start = Utc
            .timestamp_millis_opt(start_time)
            .single()
            .ok_or_else(|| ServiceError::InvalidData("invalid generation start".to_owned()))?;
        let end = Utc
            .timestamp_millis_opt(end_time - 1)
            .single()
            .ok_or_else(|| ServiceError::InvalidData("invalid generation end".to_owned()))?;
        let mut date = start.date_naive().pred_opt().ok_or_else(|| {
            ServiceError::InvalidData("session generation date overflow".to_owned())
        })?;
        let last_date = end.date_naive().succ_opt().ok_or_else(|| {
            ServiceError::InvalidData("session generation date overflow".to_owned())
        })?;
        let mut records = Vec::new();
        while date <= last_date {
            for (status, segment_start, segment_end) in week_day_segments(date)? {
                let clipped_start = segment_start.max(start_time);
                let clipped_end = segment_end.min(end_time);
                if clipped_start >= clipped_end {
                    continue;
                }
                push_merged_segment(
                    &mut records,
                    status,
                    clipped_start,
                    clipped_end,
                    source_event_time,
                )?;
            }
            date = date.succ_opt().ok_or_else(|| {
                ServiceError::InvalidData("session generation date overflow".to_owned())
            })?;
        }
        Ok(records)
    }
}

fn week_day_segments(date: NaiveDate) -> Result<Vec<(SessionStatus, i64, i64)>, ServiceError> {
    let day_start = utc_midnight(date)?;
    let shift = if is_us_daylight_time(date) {
        DAYLIGHT_SHIFT_SECONDS
    } else {
        0
    };
    let daily_break_start = DAILY_BREAK_START_SECONDS - shift;
    let daily_break_end = DAILY_BREAK_END_SECONDS - shift;
    let sunday_open = SUNDAY_OPEN_SECONDS - shift;
    let at = |seconds: i64| day_start + seconds * 1_000;
    let segments = match date.weekday() {
        Weekday::Sun => vec![
            (SessionStatus::NoTrading, at(0), at(sunday_open)),
            (SessionStatus::Regular, at(sunday_open), at(86_400)),
        ],
        Weekday::Mon | Weekday::Tue | Weekday::Wed | Weekday::Thu => vec![
            (SessionStatus::Regular, at(0), at(daily_break_start)),
            (
                SessionStatus::NoTrading,
                at(daily_break_start),
                at(daily_break_end),
            ),
            (SessionStatus::Regular, at(daily_break_end), at(86_400)),
        ],
        Weekday::Fri => vec![
            (SessionStatus::Regular, at(0), at(daily_break_start)),
            (SessionStatus::NoTrading, at(daily_break_start), at(86_400)),
        ],
        Weekday::Sat => vec![(SessionStatus::NoTrading, at(0), at(86_400))],
    };
    Ok(segments)
}

fn is_us_daylight_time(date: NaiveDate) -> bool {
    let noon = date
        .and_hms_opt(12, 0, 0)
        .expect("noon is a valid UTC time");
    let offset = New_York
        .offset_from_utc_datetime(&noon)
        .fix()
        .local_minus_utc();
    offset == -4 * 3_600
}

fn utc_midnight(date: NaiveDate) -> Result<i64, ServiceError> {
    let midnight = date
        .and_hms_opt(0, 0, 0)
        .ok_or_else(|| ServiceError::InvalidData("invalid session date".to_owned()))?;
    Ok(Utc.from_utc_datetime(&midnight).timestamp_millis())
}

fn push_merged_segment(
    records: &mut Vec<SessionRecord>,
    status: SessionStatus,
    start_time: i64,
    end_time: i64,
    source_event_time: i64,
) -> Result<(), ServiceError> {
    if let Some(last) = records.last_mut()
        && last.session.status == status
        && last.session.end_time == start_time
    {
        last.session.end_time = end_time;
        last.session.source_event_time = last.session.source_event_time.max(source_event_time);
        return Ok(());
    }
    records.push(derived_record(
        status,
        start_time,
        end_time,
        source_event_time,
    )?);
    Ok(())
}

pub fn canonicalize_sessions(
    start_time: i64,
    end_time: i64,
    records: &[SessionRecord],
) -> Result<Vec<SessionRecord>, ServiceError> {
    if end_time <= start_time {
        return Err(ServiceError::InvalidData(
            "canonical session end must be later than start".to_owned(),
        ));
    }
    let mut boundaries = vec![start_time, end_time];
    for record in records {
        if record.session.end_time <= start_time || record.session.start_time >= end_time {
            continue;
        }
        boundaries.push(record.session.start_time.max(start_time));
        boundaries.push(record.session.end_time.min(end_time));
    }
    boundaries.sort_unstable();
    boundaries.dedup();

    let mut canonical: Vec<SessionRecord> = Vec::new();
    for window in boundaries.windows(2) {
        let segment_start = window[0];
        let segment_end = window[1];
        let covering = records
            .iter()
            .filter(|record| {
                record.session.start_time <= segment_start && record.session.end_time >= segment_end
            })
            .collect::<Vec<_>>();
        let Some(max_precedence) = covering
            .iter()
            .map(|record| record.source.precedence())
            .max()
        else {
            return Err(ServiceError::InvalidData(format!(
                "missing canonical session coverage at {segment_start}"
            )));
        };
        let winners = covering
            .into_iter()
            .filter(|record| record.source.precedence() == max_precedence)
            .collect::<Vec<_>>();
        let winner = winners.iter().copied().max_by_key(|record| {
            (
                record.session.source_event_time,
                record.source_reference.as_deref().unwrap_or_default(),
            )
        });
        let Some(winner) = winner else {
            return Err(ServiceError::InvalidData(
                "canonical session winner is missing".to_owned(),
            ));
        };
        // Exness republishes its effective schedule when a session or holiday changes.
        // A later exchange revision supersedes the earlier one on the overlap.
        if winners.iter().any(|record| {
            record.session.status != winner.session.status
                && (winner.source != SessionSource::ExnessApi
                    || record.session.source_event_time == winner.session.source_event_time)
        }) {
            return Err(ServiceError::InvalidData(format!(
                "equal-precedence session conflict at {segment_start}"
            )));
        }
        let segment = SessionRecord {
            session: MarketSession::new(
                winner.session.session_market.clone(),
                winner.session.status,
                segment_start,
                segment_end,
                winner.session.source_event_time,
            )
            .map_err(|error| ServiceError::InvalidData(error.to_string()))?,
            source: winner.source,
            source_reference: winner.source_reference.clone(),
        };
        if let Some(previous) = canonical.last_mut()
            && previous.same_metadata(&segment)
            && previous.session.end_time == segment.session.start_time
        {
            previous.session.end_time = segment.session.end_time;
            previous.session.source_event_time = previous
                .session
                .source_event_time
                .max(segment.session.source_event_time);
        } else {
            canonical.push(segment);
        }
    }
    Ok(canonical)
}

fn derived_record(
    status: SessionStatus,
    start_time: i64,
    end_time: i64,
    source_event_time: i64,
) -> Result<SessionRecord, ServiceError> {
    Ok(SessionRecord {
        session: MarketSession::new("COMMODITY", status, start_time, end_time, source_event_time)
            .map_err(|error| ServiceError::InvalidData(error.to_string()))?,
        source: SessionSource::DerivedWeekly,
        source_reference: Some(WEEKLY_POLICY_REFERENCE.to_owned()),
    })
}

impl SessionRecord {
    pub fn same_metadata(&self, other: &Self) -> bool {
        self.session.session_market == other.session.session_market
            && self.session.status == other.session.status
            && self.source == other.source
            && self.source_reference == other.source_reference
            && (self.source != SessionSource::ExnessApi
                || self.session.source_event_time == other.session.source_event_time)
    }
}
