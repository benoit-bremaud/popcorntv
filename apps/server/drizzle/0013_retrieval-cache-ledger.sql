CREATE TABLE `retrieval_cache_generations` (
	`id` text PRIMARY KEY NOT NULL,
	`attempt_id` text NOT NULL,
	`backend` text NOT NULL,
	`upstream_reference` text NOT NULL,
	`source_id` text NOT NULL,
	`layout_fingerprint` text NOT NULL,
	`expected_bytes` integer NOT NULL,
	`reserved_bytes` integer NOT NULL,
	`cache_object` text,
	`reconciled_epoch` text,
	`coverage_revision` integer DEFAULT 0 NOT NULL,
	`verified_ranges` text DEFAULT '[]' NOT NULL,
	`last_opened_at` integer NOT NULL,
	`last_played_at` integer,
	`favourite` integer DEFAULT false NOT NULL,
	`priority` integer NOT NULL,
	FOREIGN KEY (`attempt_id`) REFERENCES `preparation_attempts`(`id`) ON UPDATE no action ON DELETE no action,
	CONSTRAINT "retrieval_cache_quantities" CHECK("retrieval_cache_generations"."expected_bytes" > 0 AND "retrieval_cache_generations"."expected_bytes" <= 9007199254740991 AND "retrieval_cache_generations"."reserved_bytes" >= 0 AND "retrieval_cache_generations"."reserved_bytes" <= 9007199254740991 AND "retrieval_cache_generations"."coverage_revision" >= 0 AND "retrieval_cache_generations"."last_opened_at" >= 0 AND ("retrieval_cache_generations"."last_played_at" IS NULL OR "retrieval_cache_generations"."last_played_at" >= 0) AND "retrieval_cache_generations"."priority" >= 0 AND "retrieval_cache_generations"."favourite" IN (0, 1)),
	CONSTRAINT "retrieval_cache_ranges_json" CHECK(json_valid("retrieval_cache_generations"."verified_ranges") AND json_type("retrieval_cache_generations"."verified_ranges") = 'array')
);
--> statement-breakpoint
CREATE UNIQUE INDEX `retrieval_cache_attempt_idx` ON `retrieval_cache_generations` (`attempt_id`);--> statement-breakpoint
CREATE UNIQUE INDEX `retrieval_cache_backend_idx` ON `retrieval_cache_generations` (`backend`,`upstream_reference`);--> statement-breakpoint
CREATE TABLE `retrieval_cache_pins` (
	`token` text PRIMARY KEY NOT NULL,
	`generation_id` text NOT NULL,
	FOREIGN KEY (`generation_id`) REFERENCES `retrieval_cache_generations`(`id`) ON UPDATE no action ON DELETE no action
);
--> statement-breakpoint
CREATE INDEX `retrieval_cache_pins_generation_idx` ON `retrieval_cache_pins` (`generation_id`);--> statement-breakpoint
CREATE TABLE `retrieval_cache_runtime` (
	`id` integer PRIMARY KEY NOT NULL,
	`epoch` text NOT NULL,
	CONSTRAINT "retrieval_cache_runtime_singleton" CHECK("retrieval_cache_runtime"."id" = 1)
);
