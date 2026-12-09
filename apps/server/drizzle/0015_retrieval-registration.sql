CREATE TABLE `retrieval_registrations` (
	`attempt_id` text PRIMARY KEY NOT NULL,
	`reference` text NOT NULL,
	`source_id` text NOT NULL,
	`source_name` text NOT NULL,
	`expected_bytes` integer NOT NULL,
	`layout_fingerprint` text NOT NULL,
	`installation_id` text NOT NULL,
	`client_id` text NOT NULL,
	`namespace_id` text NOT NULL,
	`storage_id` text NOT NULL,
	`dispatched_at_ms` integer,
	FOREIGN KEY (`attempt_id`) REFERENCES `preparation_attempts`(`id`) ON UPDATE no action ON DELETE no action,
	CONSTRAINT "retrieval_registrations_size_check" CHECK(typeof("retrieval_registrations"."expected_bytes") = 'integer' AND "retrieval_registrations"."expected_bytes" BETWEEN 1 AND 9007199254740991),
	CONSTRAINT "retrieval_registrations_dispatch_check" CHECK("retrieval_registrations"."dispatched_at_ms" IS NULL OR (typeof("retrieval_registrations"."dispatched_at_ms") = 'integer' AND "retrieval_registrations"."dispatched_at_ms" BETWEEN 0 AND 9007199254740991))
);
--> statement-breakpoint
CREATE INDEX `retrieval_registrations_reference_idx` ON `retrieval_registrations` (`reference`);--> statement-breakpoint
CREATE INDEX `retrieval_registrations_client_idx` ON `retrieval_registrations` (`installation_id`,`client_id`);