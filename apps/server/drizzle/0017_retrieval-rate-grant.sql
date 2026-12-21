CREATE TABLE `retrieval_rate_grants` (
	`generation_id` text PRIMARY KEY NOT NULL,
	`target_id` text NOT NULL,
	`epoch` text NOT NULL,
	`token` text NOT NULL,
	`issued_at_ms` integer NOT NULL,
	`expires_at_ms` integer NOT NULL,
	`maximum_rate` integer NOT NULL,
	`wanted_rate` integer NOT NULL,
	`state` text NOT NULL,
	FOREIGN KEY (`generation_id`) REFERENCES `retrieval_cache_generations`(`id`) ON UPDATE no action ON DELETE cascade,
	FOREIGN KEY (`target_id`) REFERENCES `preparation_targets`(`id`) ON UPDATE no action ON DELETE no action,
	CONSTRAINT "retrieval_rate_grant_lifetime" CHECK("retrieval_rate_grants"."issued_at_ms" >= 0 AND "retrieval_rate_grants"."expires_at_ms" > "retrieval_rate_grants"."issued_at_ms" AND "retrieval_rate_grants"."expires_at_ms" <= "retrieval_rate_grants"."issued_at_ms" + 30000 AND "retrieval_rate_grants"."expires_at_ms" <= 9007199254740991),
	CONSTRAINT "retrieval_rate_grant_limits" CHECK("retrieval_rate_grants"."maximum_rate" >= 0 AND "retrieval_rate_grants"."maximum_rate" <= 2147483647 AND "retrieval_rate_grants"."wanted_rate" >= 0 AND "retrieval_rate_grants"."wanted_rate" <= "retrieval_rate_grants"."maximum_rate"),
	CONSTRAINT "retrieval_rate_grant_state" CHECK("retrieval_rate_grants"."state" IN ('pending','confirmed'))
);
