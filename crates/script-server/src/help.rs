//! The tool list carries the entry points. Scripts can retrieve a section of the
//! same reference shipped to human readers, without another desktop operation.
const REFERENCE: &str = include_str!("run-api.md");
const TOPICS: &[(&str, &str)] = &[
    ("ui", "Compact UI reads"),
    ("snapshot", "Retained window observations"),
    ("flow", "Verified UI workflows"),
    ("scripts", "Saved scripts"),
    ("window", "Window observation and input"),
    ("input", "Input"),
    ("screen", "Screen observation"),
    ("tree", "Accessibility trees"),
    ("audio", "App audio transcription"),
    ("desktop", "Desktop helpers"),
    ("result", "MCP result and PNGs"),
];

pub(crate) fn reference(topic: Option<String>) -> Result<String, String> {
    let topics = || {
        TOPICS
            .iter()
            .map(|(key, _)| *key)
            .collect::<Vec<_>>()
            .join(", ")
    };
    let Some(topic) = topic else {
        return Ok(format!(
            "Use help(topic). Topics: {}. Use help(\"all\") for the full reference.",
            topics()
        ));
    };
    if topic == "all" {
        return Ok(REFERENCE.into());
    }
    let (_, heading) = TOPICS
        .iter()
        .find(|(key, _)| *key == topic)
        .ok_or_else(|| format!("Unknown help topic {topic:?}. Available: {}", topics()))?;
    let start = format!("## {heading}\n");
    let (_, body) = REFERENCE
        .split_once(&format!("\n{start}"))
        .ok_or_else(|| format!("Missing API reference section {heading}"))?;
    Ok(format!(
        "{start}{}",
        body.split("\n## ").next().unwrap_or_default().trim()
    ))
}
