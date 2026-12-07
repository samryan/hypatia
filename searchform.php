<?php
/**
 * default search form
 *
 * IDs must not collide with the search modal's #search-input (search-modal.js
 * looks it up by ID), so they are generated per form.
 */
$hypatia_search_id = wp_unique_id( 'search-form-input-' );
?>
<form role="search" method="get" class="search-form" action="<?php echo esc_url( home_url( '/' ) ); ?>">
	<div class="search-wrap">
		<label class="sr-only" for="<?php echo esc_attr( $hypatia_search_id ); ?>"><?php _e( 'Search for:', 'presentation' ); ?></label>
		<svg class="search-icon" aria-hidden="true" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" fill="currentColor"><path d="M229.66,218.34l-50.07-50.06a88.11,88.11,0,1,0-11.31,11.31l50.06,50.07a8,8,0,0,0,11.32-11.32ZM40,112a72,72,0,1,1,72,72A72.08,72.08,0,0,1,40,112Z"/></svg>
		<input type="search" placeholder="Search" name="s" id="<?php echo esc_attr( $hypatia_search_id ); ?>" value="<?php echo esc_attr( get_search_query() ); ?>" enterkeyhint="search" />
		<input class="sr-only" type="submit" value="Search" aria-hidden="true" tabindex="-1" />
	</div>
</form>
