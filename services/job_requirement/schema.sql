-- SQL schema for Job Requirement Agent metadata and configurations

CREATE TABLE IF NOT EXISTS job_requirements (
    id UUID PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    structured_requirements JSONB,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now()
);

CREATE TABLE IF NOT EXISTS prompt_versions (
    version TEXT PRIMARY KEY,
    template TEXT NOT NULL,
    temperature REAL DEFAULT 0.0,
    top_k INTEGER DEFAULT 1,
    notes TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now()
);

CREATE TABLE IF NOT EXISTS prompt_runs (
    run_id UUID PRIMARY KEY,
    job_id UUID REFERENCES job_requirements(id),
    prompt_version TEXT REFERENCES prompt_versions(version),
    params JSONB,
    response JSONB,
    metrics JSONB,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now()
);
