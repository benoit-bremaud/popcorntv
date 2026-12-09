CREATE TABLE `movie_source_searches` (
	`tmdb_id` integer PRIMARY KEY NOT NULL,
	`token` text NOT NULL,
	`state` text NOT NULL,
	`candidates` text NOT NULL,
	`updated_at_ms` integer NOT NULL,
	`retry_at_ms` integer NOT NULL
);
--> statement-breakpoint
CREATE TABLE `source_indexer_backoff` (
	`indexer_id` integer PRIMARY KEY NOT NULL,
	`until_ms` integer NOT NULL
);
