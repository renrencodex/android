package com.example.helloworld

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import com.example.helloworld.R
import com.example.helloworld.ui.theme.HelloWorldTheme

class MainActivity : ComponentActivity() {
  override fun onCreate(savedInstanceState: Bundle?) {
    super.onCreate(savedInstanceState)

    enableEdgeToEdge()
    setContent {
      HelloWorldScreen()
    }
  }
}
@Composable
fun HelloWorldScreen() {
  var clickCount by rememberSaveable { mutableIntStateOf(0) }
  var showDialog by rememberSaveable { mutableStateOf(false) }
  HelloWorldTheme {
    Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
      Column(
        modifier = Modifier.fillMaxSize(),
        verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically),
        horizontalAlignment = Alignment.CenterHorizontally,
      ) {
        Text(text = stringResource(R.string.hello_world), style = MaterialTheme.typography.headlineMedium)
        Button(onClick = {
          clickCount++
          showDialog = true
        }) {
          Text(text = stringResource(R.string.tap_button))
        }
        if (clickCount > 0) {
          Text(text = stringResource(R.string.tap_count, clickCount))
        }
      }
    }
    if (showDialog) {
      AlertDialog(
        onDismissRequest = { showDialog = false },
        title = { Text(text = stringResource(R.string.dialog_title)) },
        text = { Text(text = stringResource(R.string.dialog_message, clickCount)) },
        confirmButton = {
          TextButton(onClick = { showDialog = false }) {
            Text(text = stringResource(R.string.dialog_confirm))
          }
        },
      )
    }
  }
}
